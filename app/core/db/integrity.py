"""Reading an integrity violation: which constraint it names."""

from sqlalchemy.exc import IntegrityError


def violated_constraint(exc: IntegrityError) -> str | None:
    """The name of the constraint ``exc`` violated; asyncpg's own error, the cause of the DBAPI one, has it."""
    return getattr(exc.orig.__cause__, "constraint_name", None) if exc.orig is not None else None
