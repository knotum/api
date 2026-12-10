from ..base import Base


class CalendarBase(Base):
    __abstract__ = True
    __table_args__ = {"schema": "calendar"}
