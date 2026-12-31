"""`just billing-link-subjects <file> [--apply]`: link CRM subjects to sevDesk parts from one file (billing spec,
"Subjects and their parts"; ADR 0014; SF5-7).

The maintainer's step from `SEVDESK__PART_IDS`, which the knotum API no longer reads, to `billing.subject_part`: an
agent never runs it, and an agent session is refused. The file holds the setting's value, one JSON object of subject
labels and part ids: `{"Mathe": 1234567}`. Labels are stripped, as the setting stripped them.

It reads the parts of the configured sevDesk account - nothing is written there - and checks every label: a CRM
subject has exactly that title, the account lists the part, and the subject is not linked to another part. One
problem refuses the whole file. Without `--apply` it writes nothing; with it, it stores all links in one transaction.
It only adds, so a second run changes nothing.

The file is named by an absolute path outside every git work tree, as for `just billing-backfill`, and refused before
it is read and before anything connects. The output holds counts, reasons and the file's labels - never a part's name,
an id or the database URL.
"""

import argparse
import asyncio
import json
from collections.abc import Mapping
from enum import StrEnum

from pydantic import PositiveInt, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli.billing_backfill import MappingRefusedError, check_path
from app.core.agent_session import in_agent_session
from app.core.config import get_settings
from app.core.db import Database
from app.core.db.models import Subject
from app.core.errors import DomainError
from app.services.billing.sevdesk import SevdeskConnect, sevdesk_connect, translated
from app.services.billing.subject_parts import linked_parts, store_link

_PARTS: TypeAdapter[dict[str, int]] = TypeAdapter(dict[str, PositiveInt])
_FAILED = "billing-link-subjects failed, nothing written"


class Reason(StrEnum):
    NO_SUBJECT = "no CRM subject has exactly this title"
    NO_PART = "the sevDesk account does not list the part"
    LINKED_ELSEWHERE = "the subject is linked to another part"


def read_links(given: str) -> dict[str, int]:
    """Check the path, then read the file's labels and part ids; anything but one flat object is refused whole."""
    path = check_path(given)
    try:
        pairs = json.loads(path.read_bytes().decode("utf-8-sig"), object_pairs_hook=list)
        # A repeated key is refused, not settled by its last value.
        if not isinstance(pairs, list) or not all(isinstance(pair, tuple) for pair in pairs):
            raise MappingRefusedError("the file is not one JSON object of labels and part ids")
        links = _PARTS.validate_python({label.strip(): part_id for label, part_id in pairs})
    except OSError:  # its message names the path
        raise MappingRefusedError("the file cannot be read") from None
    except ValidationError, ValueError:  # their messages repeat the input
        raise MappingRefusedError("the file is not one JSON object of labels and part ids") from None
    if not links or "" in links:
        raise MappingRefusedError("the file names no subject, or an empty one")
    if len(links) != len(pairs):
        raise MappingRefusedError("the file names a subject twice")
    return links


async def link_subjects(
    session: AsyncSession, connect: SevdeskConnect, links: Mapping[str, int], *, apply: bool
) -> list[str]:
    """Check every link against the CRM, the confirmed account and the links stored; with ``apply`` store them. The
    answer is the report's lines; a problem is a ``MappingRefusedError`` that names every one."""
    async with translated("link_subjects"), connect() as client:
        account_id = client.account_id
        listed = {part.id for part in await client.parts()}
    titles = await session.execute(select(Subject.title, Subject.id).where(Subject.title.in_(links)))
    subject_ids = {title: subject_id for title, subject_id in titles}
    linked = await linked_parts(session, account_id)

    problems = []
    for label, part_id in links.items():
        if label not in subject_ids:
            problems.append(f"{label}: {Reason.NO_SUBJECT}")
        if part_id not in listed:
            problems.append(f"{label}: {Reason.NO_PART}")
        if linked.get(label, part_id) != part_id:
            problems.append(f"{label}: {Reason.LINKED_ELSEWHERE}")
    if problems:
        raise MappingRefusedError("\n".join([f"{len(problems)} problems", *problems]))

    new = {label: part_id for label, part_id in links.items() if label not in linked}
    if apply:
        # By id: two runs never wait for each other in a circle.
        for label in sorted(new, key=lambda label: subject_ids[label]):
            await store_link(session, account_id, subject_ids[label], part_id=new[label], expected_part_id=None)
    return [f"links: {len(new)} {'added' if apply else 'to add'}, {len(links) - len(new)} unchanged"]


async def run(file: str, *, apply: bool) -> None:
    """Refuse a bad path or file before anything connects, then check it whole and write all of it or nothing. A
    failure prints its code or class, never its message: that may name the URL or an account."""
    try:
        links = read_links(file)
    except MappingRefusedError as exc:
        raise SystemExit(f"billing-link-subjects refused: {exc}") from None
    try:
        settings = get_settings()
        db = Database.from_url(str(settings.db.url))
    except ValueError, SQLAlchemyError:
        raise SystemExit("billing-link-subjects refused: the settings cannot be read") from None
    try:
        async with db.session(write=apply) as session:
            lines = await link_subjects(session, sevdesk_connect(settings.sevdesk), links, apply=apply)
    except MappingRefusedError as exc:
        raise SystemExit(f"billing-link-subjects refused, nothing written: {exc}") from None
    except DomainError as exc:
        raise SystemExit(f"{_FAILED}: {exc.code}") from None
    except (SQLAlchemyError, OSError) as exc:
        raise SystemExit(f"{_FAILED}: {type(exc).__name__}") from None
    finally:
        await db.dispose()

    for line in lines:
        print(line)
    print("written in one transaction" if apply else "dry run: nothing written; pass --apply to write")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="just billing-link-subjects", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("file", help="absolute path of the JSON file, outside every git work tree")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing is written")
    return parser


def main() -> None:
    arguments = build_parser().parse_args()
    if in_agent_session():
        raise SystemExit("billing-link-subjects never runs in an agent session")
    asyncio.run(run(arguments.file, apply=arguments.apply))


if __name__ == "__main__":
    main()
