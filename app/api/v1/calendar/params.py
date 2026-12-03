"""Path vocabulary of the calendar routes; endpoint signatures use these aliases only."""

import uuid
from typing import Annotated

from fastapi import Path

MailboxId = Annotated[
    uuid.UUID,
    Path(description="ID of the mailbox.", examples=["6f1d3b5a-7c9e-4a2b-8d4f-1e3a5c7b9d0f"]),
]
