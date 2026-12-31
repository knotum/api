set shell := ["bash", "-cu"]

# --- Quality ---

lint:
    uv run ruff check

format-check:
    uv run ruff format --check

typecheck:
    uv run ty check

static-checks: lint format-check typecheck openapi-check

check: static-checks test-without-db

check-all: static-checks test

# --- Contract ---

# Regenerate openapi.json (the source of truth API consumers generate clients from).
openapi:
    uv run python scripts/dump_openapi.py

# Fail if the committed openapi.json is stale relative to the current API.
openapi-check: openapi
    #!/usr/bin/env bash
    if git diff --exit-code -- openapi.json; then
        printf '\033[1;32mopenapi.json is up to date!\033[0m\n'
    else
        printf '\033[1;31mopenapi.json is stale: run `just openapi` and commit.\033[0m\n' >&2
        exit 1
    fi

# --- Clients ---

python_client_dir := "build/clients/python/knotum-api-client"
python_client_templates := "clients/python/templates"
python_client_config := "clients/python/config.yml"

# Generate the clients from the openapi.json contract.
generate-clients: generate-python-client

# Generate only the Python client.
generate-python-client:
    @mkdir -p {{ quote(python_client_dir) }}
    uvx \
        --from "openapi-python-client==0.29.0" \
        --with "ruff==0.16.2" \
        openapi-python-client generate \
        --path openapi.json \
        --config {{ quote(python_client_config) }} \
        --custom-template-path {{ quote(python_client_templates) }} \
        --meta uv \
        --fail-on-warning \
        --overwrite \
        --output-path {{ quote(python_client_dir) }}

# Build the clients from the generated source code.
build-clients: build-python-client

# Build only the Python client.
build-python-client: generate-python-client
    uv build {{ quote(python_client_dir) }} --no-sources --clear --out-dir dist/python

# Build and smoke-test the generated clients as installable distributions.
test-clients: test-python-client

# Verify both Python distribution formats can be installed and imported.
test-python-client: build-python-client
    uv run --isolated --no-project --with dist/python/*.whl python scripts/smoke_test_python_client.py
    uv run --isolated --no-project --with dist/python/*.tar.gz python scripts/smoke_test_python_client.py

# --- FastAPI ---

# A local clone of knotum/core; KNOTUM_CORE_DIR points elsewhere.
knotum_core := env("KNOTUM_CORE_DIR", "../core")

dev:
    @echo "Starting the knotum API server..."
    @uv run fastapi dev --reload-dir app

dev-local-core:
    @echo "Starting the knotum API server with editable knotum-core..."
    @uv run --with-editable {{ quote(knotum_core) }} fastapi dev --reload-dir app --reload-dir {{ quote(knotum_core / "src") }}

# --- Testing ---

test:
    uv run pytest -m "not contract"

test-coverage:
    uv run pytest -m "not contract" --cov=app --cov-report=term-missing:skip-covered --cov-report=xml:coverage.xml

test-db:
    uv run pytest -m db

test-without-db:
    uv run pytest -m "not db and not contract"

test-v:
    uv run pytest -v

test-file file:
    uv run pytest {{ quote(file) }}

test-one test:
    uv run pytest -k {{ quote(test) }}

# Mutation run over the billing and auth code (docs/specs/test-budget.md): one throwaway Postgres for the run, a
# database per mutant process, a fresh `mutants/` each time; prints the score per directory. Slow, not in `check`.
mutate:
    #!/usr/bin/env bash
    set -euo pipefail
    container=$(docker run --detach --rm --env POSTGRES_PASSWORD=mutmut --publish 127.0.0.1::5432 postgres:17)
    trap 'docker rm --force "$container" >/dev/null' EXIT
    port=$(docker port "$container" 5432/tcp | head -n 1 | cut -d : -f 2)
    for _ in $(seq 60); do
        docker exec "$container" pg_isready --host 127.0.0.1 --username postgres --quiet && break
        sleep 1
    done
    docker exec "$container" pg_isready --host 127.0.0.1 --username postgres --quiet
    if [ -f mutmut-results.txt ]; then mv mutmut-results.txt mutmut-results.before.txt; fi
    rm -rf mutants
    start=$SECONDS
    TEST_DB__URL="postgresql+asyncpg://postgres:mutmut@127.0.0.1:${port}/postgres" uv run mutmut run
    printf 'runtime: %d min\n' $(( (SECONDS - start) / 60 ))
    uv run mutmut results --all true > mutmut-results.txt
    printf "%-26s %7s %8s %9s %9s %6s %6s\n" directory killed timeout survived "no tests" other score
    awk -F ': ' '
        { sub(/^ +/, "", $1); split($1, part, "."); dir = part[1] "/" part[2] "/" part[3] }
        { if (part[2] == "api") dir = dir "/" part[4] }
        { status = ($2 ~ /^(killed|timeout|survived|no tests)$/) ? $2 : "other"; count[dir, status]++; dirs[dir] = 1 }
        END {
            for (dir in dirs) {
                caught = count[dir, "killed"] + count[dir, "timeout"]
                missed = count[dir, "survived"] + count[dir, "no tests"] + count[dir, "other"]
                printf "%-26s %7d %8d %9d %9d %6d %5.1f%%\n", dir, count[dir, "killed"], count[dir, "timeout"], \
                    count[dir, "survived"], count[dir, "no tests"], count[dir, "other"], 100 * caught / (caught + missed)
            }
        }' mutmut-results.txt | sort

# --- Workers ---

# Run the housekeeping worker loop locally (deletes auth sessions and one-time tokens 30 days past expiry and finished jobs; beats for /health).
worker-housekeeping:
    uv run python -m app.workers.housekeeping

# Run the jobs worker loop locally (works the job queue in system.job one job at a time; beats for /health).
worker-jobs:
    uv run python -m app.workers.jobs

# --- Auth ---

# Seed a client with grants in both modes: <client_id> --application "<scopes>" --delegated "<scopes>"
[positional-arguments]
bootstrap-client *args:
    uv run python -m app.cli.bootstrap client "$@"

# Ensure an enabled admin account and print its invitation or reset token: --party-id <uuid> --email <address>
[positional-arguments]
bootstrap-admin *args:
    uv run python -m app.cli.bootstrap admin "$@"

# --- Demo data ---

# Write synthetic families, students, payers, rates and lessons for local screens; run again in the same month, it
# changes nothing (a later month adds that month's lessons). It refuses any database host but localhost or a
# loopback address, any driver but postgresql+asyncpg and any query parameter.
seed-demo:
    uv run python -m app.cli.seed_demo

# --- Billing data ---

# The maintainer's data step, against the configured database - production included: an agent never runs it.
# Check a confirmed payer mapping CSV from outside the repository, and write it only with --apply: <file> [--apply]
[positional-arguments]
billing-backfill *args:
    uv run python -m app.cli.billing_backfill "$@"

# The maintainer's step from SEVDESK__PART_IDS to subject links, against the configured database and sevDesk account:
# an agent never runs it. Check a JSON file of labels and part ids, and store it only with --apply: <file> [--apply]
[positional-arguments]
billing-link-subjects *args:
    uv run python -m app.cli.link_subjects "$@"

# --- sevDesk ---
# These call sevDesk: only the maintainer runs them, never CI. The trial's settings come from its env file, outside
# the repository (KNOTUM_API_SEVDESK_TRIAL_ENV overrides the path), and never mix with SEVDESK__ variables of the
# shell, which would take precedence over the file.

# Read-only contract tests against the synthetic sevDesk trial account; without a trial env file, nothing runs.
contract-sevdesk:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "${CI:-}" ]; then echo "contract-sevdesk never runs in CI" >&2; exit 1; fi
    source {{ quote(justfile_directory() / "scripts/sevdesk_trial_env.sh") }} {{ quote(justfile_directory()) }}
    if [ ! -f "$env_file" ]; then echo "no trial configured: $env_file does not exist"; exit 0; fi
    KNOTUM_API_CONTRACT_RUN=1 uv run --env-file "$env_file" pytest -m contract

# Check the configured sevDesk ids, read-only: `just sevdesk-doctor trial|live [--discover]`; with
# `--invoice-number <number>` (repeatable) list what the invoiceNumber filter finds instead (billing spec, Q19).
[positional-arguments]
sevdesk-doctor account *args:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "${CI:-}" ]; then echo "sevdesk-doctor never runs in CI" >&2; exit 1; fi
    usage="sevdesk-doctor takes trial or live and at most --discover, or --invoice-number <number> (repeatable)"
    account="$1"
    shift
    if [ "$*" != "--discover" ]; then
        rest=("$@")
        while [ "${#rest[@]}" -gt 0 ]; do
            if [ "${#rest[@]}" -ge 2 ] && [ "${rest[0]}" = "--invoice-number" ] \
                && [[ "${rest[1]}" =~ ^[A-Z0-9][A-Z0-9._-]{0,31}$ ]]; then
                rest=("${rest[@]:2}")
            else
                echo "$usage" >&2; exit 1
            fi
        done
    fi
    case "$account" in
        trial)
            source {{ quote(justfile_directory() / "scripts/sevdesk_trial_env.sh") }} {{ quote(justfile_directory()) }}
            if [ ! -f "$env_file" ]; then echo "no trial configured: $env_file does not exist" >&2; exit 1; fi
            exec uv run --env-file "$env_file" python -m app.cli.sevdesk_doctor --account trial "$@" ;;
        live)
            exec uv run python -m app.cli.sevdesk_doctor --account live "$@" ;;
        *)
            echo "the account is trial or live, not $account" >&2; exit 1 ;;
    esac

# Walk the sevDesk spike against the trial account (writes there): [--step STEP ...]
[positional-arguments]
sevdesk-spike *args:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "${CI:-}" ]; then echo "sevdesk-spike never runs in CI" >&2; exit 1; fi
    source {{ quote(justfile_directory() / "scripts/sevdesk_trial_env.sh") }} {{ quote(justfile_directory()) }}
    if [ ! -f "$env_file" ]; then echo "no trial configured: $env_file does not exist" >&2; exit 1; fi
    exec uv run --env-file "$env_file" python -m scripts.sevdesk_spike "$@"

# --- Docker ---

docker-build image="knotum-api:local":
    @test -n "${KNOTUM_READ_TOKEN:-}" || (echo 'Set KNOTUM_READ_TOKEN, for example: export KNOTUM_READ_TOKEN=$(gh auth token)' >&2; exit 1)
    docker build --secret id=github_token,env=KNOTUM_READ_TOKEN -f dockerfile -t ghcr.io/knotum/api:sha-$(git rev-parse --short=12 HEAD) .
    docker tag ghcr.io/knotum/api:sha-$(git rev-parse --short=12 HEAD) {{ quote(image) }}

# CLAUDECODE passes through, so an agent session keeps its refusal of a database that is not local.
docker-run image="knotum-api:local":
    docker run --rm --env-file .env -e CLAUDECODE -p 8000:8000 {{ quote(image) }}
