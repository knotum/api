"""Which database counts as local, and the refusal an agent session gets for any other.

The configured database may be production. In an agent session (`app.core.agent_session`) `Database.from_url` and
the online migrations refuse a URL that names no local host, before an engine exists; `seed-demo` refuses one always.
"""

import ipaddress
from enum import StrEnum

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.agent_session import AGENT_SESSION_VARIABLE, in_agent_session

# The driver the app connects with; it takes the host from the URL alone.
APP_DRIVER = "postgresql+asyncpg"


class HostClass(StrEnum):
    """The kinds of host that count as local."""

    LOCALHOST = "localhost"
    LOOPBACK = "loopback address"


class NotLocalError(Exception):
    """The database URL names no local host. The message names what kind of host it is, never the host."""


def local_host_class(url: str) -> HostClass:
    """Return the class of the URL's host if it is local; raise ``NotLocalError`` otherwise, failing closed.

    ``localhost`` and a loopback address (IPv4 or IPv6) pass, nothing else. A single-label name is refused: it may be
    a compose service, but as well a tailnet machine (MagicDNS answers short names) or the production database's
    service on the deploy network. Refused too: no host, several hosts, a URL that cannot be parsed, any driver but
    the app's (another one may read the host from its environment, as libpq does with ``PGHOSTADDR`` and
    ``PGSERVICE``) - and any query parameter, since one (``host``) can name another host.
    """
    try:
        parsed = make_url(url)
    except ArgumentError, ValueError:
        raise NotLocalError("the database URL cannot be parsed") from None
    if parsed.drivername != APP_DRIVER:
        raise NotLocalError(f"the database URL does not use the driver {APP_DRIVER}")
    if parsed.query:
        raise NotLocalError("the database URL carries query parameters")
    host = parsed.host
    if not host:
        raise NotLocalError("the database URL names no host")

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if address.is_loopback:
            return HostClass.LOOPBACK
        raise NotLocalError("the host is an address that is not loopback")

    if host.lower() == "localhost":
        return HostClass.LOCALHOST
    raise NotLocalError("the host is a name other than localhost")


def refuse_remote_database_in_agent_session(url: str) -> None:
    """In an agent session, exit unless ``url`` names a local host; outside one, do nothing.

    Called before an engine is created, so a refusal opens no connection. The message names the kind of host, never
    the URL.
    """
    if not in_agent_session():
        return
    try:
        local_host_class(url)
    except NotLocalError as exc:
        raise SystemExit(
            f"refused in an agent session ({AGENT_SESSION_VARIABLE}=1): {exc}; agents reach only a local database"
        ) from None
