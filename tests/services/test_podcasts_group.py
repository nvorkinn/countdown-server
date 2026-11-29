"""Test accounts.may_use_podcasts: Podcasts are for the members of PODCASTS_GROUP, and accounts.links says so."""

import pytest

from broker.clients import pocket_id
from broker.services import accounts
from tests import fake_nrk

MEMBER, OTHER = "member-user", "other-user"


@pytest.fixture
def grouped(app, monkeypatch):
    """PODCASTS_GROUP set, and Pocket ID putting MEMBER in it and OTHER not; returns who Pocket ID was asked about."""
    app.config["PODCASTS_GROUP"] = "podcasts"
    asked = []

    def groups_of(user_id):
        asked.append(user_id)
        return frozenset({"countdown", "podcasts"} if user_id == MEMBER else {"countdown"})

    monkeypatch.setattr(pocket_id, "groups_of", groups_of)
    with app.app_context():
        yield asked


def test_with_no_group_set_everyone_may_and_pocket_id_isnt_asked(app, monkeypatch):
    monkeypatch.setattr(pocket_id, "groups_of", lambda _: pytest.fail("Pocket ID was asked"))
    with app.app_context():
        assert accounts.may_use_podcasts(OTHER)
        assert accounts.may_use_podcasts(OTHER, frozenset())


def test_a_device_asks_pocket_id(grouped):
    assert accounts.may_use_podcasts(MEMBER)
    assert not accounts.may_use_podcasts(OTHER)
    assert grouped == [MEMBER, OTHER]


def test_a_browser_goes_by_the_logins_groups(grouped):
    assert accounts.may_use_podcasts(OTHER, frozenset({"podcasts"}))
    assert not accounts.may_use_podcasts(MEMBER, frozenset({"countdown"}))
    assert grouped == []


def test_nrk_is_linked_only_for_a_member(grouped):
    fake_nrk.link(MEMBER)
    fake_nrk.link(OTHER)

    assert accounts.links(MEMBER).nrk.linked
    assert not accounts.links(OTHER).nrk.linked


def test_an_account_without_nrk_doesnt_ask_pocket_id(grouped):
    assert not accounts.links(MEMBER).nrk.linked
    assert grouped == []
