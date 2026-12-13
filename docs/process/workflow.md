# Workflow

How work moves from a spec to a merged PR, for the knotum API and knotum Site alike. The rules are in each repo's
`AGENTS.md`; this page holds the flow and its reasons. The specs (`docs/specs/`) hold the content: an issue or a PR
links them and never copies their text.

## Issues

The issue forms live in [knotum/.github](https://github.com/knotum/.github); each sets its issue type. An agent
sets the type and the parent itself: `gh issue create --type Task --parent <feature>`.

| Type | What it is | Opened by | Closed by |
|---|---|---|---|
| **Feature** | A goal of the roadmap, usable on its own: its purpose in two sentences, links to the roadmap section, the specs and the mockups. Its tasks are its sub-issues. | the maintainer, or an agent on the maintainer's request | the maintainer |
| **Task** | One slice of a merged spec, built by one PR. It links the slice; the slice's criteria are the task's. | an agent, once the spec is merged | its PR's `Fixes #n` |
| **Bug** | Something that does not work as its spec or contract says. | anyone | its PR's `Fixes #n` |

## The board

The [knotum project](https://github.com/orgs/knotum/projects/1) runs a task through _Todo_, _Ready_, _In progress_
and _Done_. `triage.yml` puts every issue and PR on it with its Module and assignee
([`project-intake.md`](../specs/project-intake.md)); the project's built-in workflows set _Done_.

| Who | Does |
|---|---|
| The maintainer | sets a task's priority and moves it to _Ready_; sets a PR to Ready for review, merges it, closes a Feature |
| An agent | opens Task and Bug issues, takes a _Ready_ task and sets it to _In progress_, says when a PR's questions are answered |

## Flow

1. **Spec.** A larger arc starts with its spec PR, `Part of #<feature>`. Its open questions go into the blocks below;
   the maintainer merges it.
2. **Tasks.** After the merge an agent opens one Task per slice, titled with the slice (`P0-3 - <name>`), as a
   sub-issue of the Feature. Nothing is built that no Task asks for.
3. **Ready.** The maintainer sets the priority and moves the next tasks to _Ready_.
4. **Start.** An agent takes a _Ready_ task, sets it to _In progress_ and creates the branch from the issue, which
   links it: `gh issue develop <n> --base main --name <type>/<slug> --checkout`. In a stack, `--base` is the
   branch below.
5. **PR.** A draft from the pull request template, `Fixes #<task>`. A slice split into a stack says
   `Part of #<task>` in every PR but the last. The shared check (`pr-check.yml`) holds title, issue line and
   `Review:` line; a revert made with GitHub's button needs a `revert:` title and both lines too.
6. **Questions.** Open questions go into the PR's blocks; while one is open, the PR stays a draft labelled
   `needs-answers`.
7. **Answered.** Once every answer is worked in, the agent removes the label and comments
   "All questions answered and worked in, ready for review".
8. **Merge.** The maintainer sets Ready for review, reviews and merges; `Fixes` closes the task. When a Feature's
   tasks are done, the maintainer closes it.
9. **Handoff.** At the end of a session, as a comment on the task (in the form of the
   [agent work guide](../agent-work.md#handoff)) and in the chat.

## Open questions in a PR

A question stays in the PR it arises in, in one of three blocks of the description:

- **Decide** - only money, legal texts and what families see, where the paths are genuinely open; about five at
  most. Each question is a review comment on its spec or code line with the options and a proposal, and the block
  links them, numbered. An agent posts each as a single line comment (`gh api` on the pull request's `comments`
  route), not as a review: a review asks for the maintainer's dialog (`AGENTS.md`, _Agent safeguards_).
- **Proposals** - one line each, checked in advance; unchecking a line means "no".
- **Decided by the agent** - reversible points under _Decide yourself_ in `AGENTS.md`, each with its reason, for
  information.

A question that is the same in both repos stands in one PR; the other links it. Agents work under the
maintainer's login, so every comment an agent posts starts with `<!-- agent -->`, and an agent never unchecks a
proposal. An answer is an unmarked comment from the maintainer's login, or a proposal the maintainer unchecked; it
settles what to build, never an action: a live call, a data step or a merge needs the maintainer in the session.

## Why

- **One source per fact.** The spec holds the content, the issue the work on it. An issue that copies its spec
  drifts from it with the first amendment.
- **Only what a task asks for.** Priority and _Ready_ are how the maintainer sets scope and order; an agent that
  builds ahead spends review time on work nobody scheduled.
- **Questions where they arise.** An answer next to the line it changes is found again in review and in the
  history; a chat is gone after the session. The blocks cost the maintainer different amounts of attention: a
  _Decide_ question needs thought, so they are few; a proposal needs a glance; a ruling needs nothing unless it
  is wrong.
- **The label and the comment** let the maintainer filter for what waits on an answer and see when a PR is ready
  for review without reading it first.
- **The maintainer keeps the gates**: priority, readiness, review and merge are judgements, and the squash merge is
  the only way onto `main` ([`release-flow.md`](../specs/release-flow.md), decisions C and F). Agents do the
  bookkeeping that would otherwise be forgotten.
- **The handoff on the issue** outlives the session: the next one finds the state where the work is tracked.
