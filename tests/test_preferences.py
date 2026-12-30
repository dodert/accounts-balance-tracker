"""Interface preferences (#239): language, format and time zone are kept in the user's own database."""
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_multi_user import admin_client, fast_argon2, invite, make_app, sign_up  # noqa: F401 (fixture)

PREFS = {"lang": "es", "locale": "es-ES", "time_zone": "America/Argentina/Buenos_Aires"}


def test_preferences_start_unsaved_and_are_stored(client, tmp_path):
    """A new database has no preferences; saving them keeps them, also after a restart."""
    assert client.get("/api/preferences").json() == {"saved": False, "lang": "", "locale": "", "time_zone": "",
                                                     "institution_boxes": None, "investment_days": 3}
    assert client.put("/api/preferences", json=PREFS).json() == {"saved": True, **PREFS, "institution_boxes": None, "investment_days": 3}
    restarted = TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR")))
    assert restarted.get("/api/preferences").json() == {"saved": True, **PREFS, "institution_boxes": None, "investment_days": 3}
    # Empty values mean the defaults, and are kept as chosen
    empty = {"lang": "en", "locale": "", "time_zone": ""}
    assert client.put("/api/preferences", json=empty).status_code == 200
    assert client.get("/api/preferences").json() == {"saved": True, **empty, "institution_boxes": None, "investment_days": 3}


def test_group_by_institution_is_stored_with_the_preferences(client):
    """'Group by institution' (#243) is kept as true or false; a save that leaves it out doesn't change it."""
    assert client.put("/api/preferences", json={**PREFS, "institution_boxes": True}).json()["institution_boxes"] is True
    assert client.get("/api/preferences").json() == {"saved": True, **PREFS, "institution_boxes": True, "investment_days": 3}
    assert client.put("/api/preferences", json=PREFS).json()["institution_boxes"] is True
    assert client.put("/api/preferences", json={**PREFS, "institution_boxes": False}).status_code == 200
    assert client.get("/api/preferences").json()["institution_boxes"] is False


def test_investment_days_are_stored_with_the_preferences(client):
    """The days to get investments' money (#250) default to 3, are kept, and a save that leaves them out keeps them."""
    assert client.get("/api/preferences").json()["investment_days"] == 3
    assert client.put("/api/preferences", json={**PREFS, "investment_days": 7}).json()["investment_days"] == 7
    assert client.put("/api/preferences", json=PREFS).json()["investment_days"] == 7
    assert client.put("/api/preferences", json={**PREFS, "investment_days": 0}).status_code == 200
    assert client.get("/api/preferences").json()["investment_days"] == 0


def test_preferences_reject_bad_values(client):
    """Values that are not a language, locale or time zone are refused and nothing is stored."""
    for body in ({"lang": "<b>"}, {"locale": "es ES"}, {"time_zone": "Europe/Madrid;"}, {"lang": "e" * 21},
                 {"time_zone": "x" * 65}, {"lang": 3}, {"institution_boxes": "yes"}, {"institution_boxes": 1},
                 {"investment_days": -1}, {"investment_days": 31}, {"investment_days": "3"}, {"investment_days": 2.5}):
        assert client.put("/api/preferences", json=body).status_code == 422, body
    assert client.get("/api/preferences").json()["saved"] is False


def test_preferences_are_per_user(tmp_path):
    """With several users, each one has their own preferences (in their encrypted database)."""
    app = make_app(tmp_path)
    admin = admin_client(app, tmp_path)
    ana, _ = sign_up(app, invite(admin))
    bob, _ = sign_up(app, invite(admin), username="bob", email="bob@example.com", password="bob-password")
    assert ana.put("/api/preferences", json=PREFS).status_code == 200
    assert ana.get("/api/preferences").json() == {"saved": True, **PREFS, "institution_boxes": None, "investment_days": 3}
    assert bob.get("/api/preferences").json()["saved"] is False


def test_preferences_in_the_demo_stay_in_the_demo(client):
    """In the demo, preferences go to the demo's own database, not the real one."""
    assert client.post("/api/demo").status_code in (200, 201, 204)
    client.put("/api/preferences", json=PREFS)
    assert client.get("/api/preferences").json()["saved"] is True
    client.delete("/api/demo")
    assert client.get("/api/preferences").json()["saved"] is False
