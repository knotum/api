"""Whether a coding agent runs this process.

Claude Code sets ``CLAUDECODE=1`` in the shell of every command it runs, and `just`, `uv`, the app and `docker run -e
CLAUDECODE` pass it on. The code checks that refuse a live system to an agent read it here; no setting or flag turns
them off. Another agent tool does not set it, which is why billing slices run only in Claude Code (`AGENTS.md`).
"""

import os

AGENT_SESSION_VARIABLE = "CLAUDECODE"


def in_agent_session() -> bool:
    """Whether the process descends from a Claude Code shell."""
    return os.environ.get(AGENT_SESSION_VARIABLE) == "1"
