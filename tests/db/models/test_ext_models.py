from sqlalchemy import inspect


def test_party_and_discord_account_know_nothing_of_each_other():
    """A Discord link is identity, written only through auth (ADR 0009); like a user account, it is no part of the
    party's ORM graph (ADR 0008), so no CRM load or cascade can reach it."""
    from app.core.db.models import DiscordAccount, Party

    assert [rel.key for rel in inspect(Party).relationships if rel.mapper.class_ is DiscordAccount] == []
    assert list(inspect(DiscordAccount).relationships) == []
