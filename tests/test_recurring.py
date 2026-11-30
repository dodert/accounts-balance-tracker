"""Recurring contributions (#208)."""
from datetime import date

import pytest

from app import clock
from app.models import Frequency
from app.recurring import MAX_OCCURRENCES, occurrences

TODAY = date(2026, 6, 15)


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(clock, "today", lambda: TODAY)
    return TODAY


def days(frequency, day, start, end=None, until=TODAY):
    return [d.isoformat() for d in occurrences(Frequency(frequency), day, start, end, until)]


def test_monthly_falls_on_the_last_day_of_shorter_months():
    """Monthly on day 31: 28/29 February, 30 April, and the 31st again when the month has it."""
    assert days("monthly", 31, date(2024, 1, 1), until=date(2024, 5, 31)) == [
        "2024-01-31", "2024-02-29", "2024-04-01", "2024-04-30", "2024-05-31"]  # Sunday 31 March: Monday 1 April
    assert days("monthly", 30, date(2025, 2, 1), until=date(2025, 3, 31)) == ["2025-02-28", "2025-03-31"]


def test_a_weekend_day_moves_to_the_next_monday():
    """A day of the month on a Saturday or Sunday moves to the Monday after, also into the next month; weekly
    contributions keep the weekday chosen."""
    assert days("monthly", 10, date(2026, 1, 1), until=date(2026, 3, 10)) == [
        "2026-01-12", "2026-02-10", "2026-03-10"]  # Saturday 10 January: Monday 12
    assert days("monthly", 31, date(2026, 1, 1), until=date(2026, 3, 31)) == [
        "2026-02-02", "2026-03-02", "2026-03-31"]  # Saturday 31 January, Saturday 28 February
    assert days("yearly", 28, date(2026, 2, 1), until=date(2027, 3, 1)) == ["2026-03-02", "2027-03-01"]
    # Not due until the Monday it moved to; the end applies to the day before it moved
    assert days("monthly", 4, date(2026, 7, 1), until=date(2026, 7, 5)) == []
    assert days("monthly", 4, date(2026, 7, 1), end=date(2026, 7, 4), until=date(2026, 7, 6)) == ["2026-07-06"]
    assert days("weekly", 6, date(2026, 6, 1), until=date(2026, 6, 14)) == ["2026-06-06", "2026-06-13"]


def test_a_period_whose_day_is_before_the_start_is_skipped():
    """Starting after the chosen day skips that period; quarterly and yearly keep counting from the start's month."""
    assert days("monthly", 5, date(2026, 2, 20)) == ["2026-03-05", "2026-04-06", "2026-05-05", "2026-06-05"]
    assert days("quarterly", 5, date(2026, 2, 20), until=date(2027, 3, 1)) == ["2026-05-05", "2026-08-05",
                                                                                "2026-11-05", "2027-02-05"]
    assert days("quarterly", 5, date(2026, 2, 5), until=date(2026, 6, 1)) == ["2026-02-05", "2026-05-05"]
    assert days("yearly", 29, date(2024, 2, 1), until=date(2026, 12, 31)) == ["2024-02-29", "2025-02-28",
                                                                               "2026-03-02"]


def test_weekly_falls_on_the_chosen_weekday():
    """Weekly on day 1 (Monday) from a Wednesday: the following Mondays, every 7 days."""
    assert days("weekly", 1, date(2026, 6, 3), until=date(2026, 6, 22)) == ["2026-06-08", "2026-06-15", "2026-06-22"]
    assert days("weekly", 3, date(2026, 6, 3), until=date(2026, 6, 10)) == ["2026-06-03", "2026-06-10"]


def test_nothing_after_the_end_or_today():
    """The end is included; nothing after it, nor after `until` (the user's today)."""
    assert days("monthly", 10, date(2026, 1, 1), end=date(2026, 3, 10)) == ["2026-01-12", "2026-02-10", "2026-03-10"]
    assert days("monthly", 20, date(2026, 6, 1)) == []  # 20 June is after today
    assert days("monthly", 1, date(2027, 1, 1)) == []


def _fund(client, type_="investment"):
    return client.post("/api/accounts", json={"name": "Fund", "type": type_}).json()


def _schedule(**values):
    return {"amount": 1000000, "frequency": "monthly", "day": 5, "start": "2026-01-01", "note": "Monthly"} | values


def test_a_schedule_in_the_past_creates_every_contribution_due(client, today):
    """Saving a schedule that started in the past creates its contributions up to today, linked to it."""
    fund = _fund(client)
    r = client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule())
    assert r.status_code == 201
    s = r.json()
    assert s | {"id": 0} == {"id": 0, "account_id": fund["id"], "amount": 1000000, "frequency": "monthly", "day": 5,
                             "start": "2026-01-01", "end": None, "note": "Monthly"}
    made = client.get("/api/contributions").json()
    assert [c["date"] for c in made] == ["2026-01-05", "2026-02-05", "2026-03-05", "2026-04-06", "2026-05-05",
                                         "2026-06-05"]  # Sunday 5 April: Monday 6
    assert {(c["amount"], c["note"], c["schedule_id"]) for c in made} == {(1000000, "Monthly", s["id"])}
    # Reading again creates nothing more
    assert len(client.get("/api/contributions").json()) == 6
    assert client.get("/api/schedules", params={"account_id": fund["id"]}).json() == [s]


def test_contributions_due_since_the_last_visit_are_created_when_read(client, today, monkeypatch):
    """A day later, the contribution of that day appears when the data is read, once, next to the manual ones."""
    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-06-16", "amount": 50000})
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule(day=16, start="2026-06-01"))
    assert [c["date"] for c in client.get("/api/contributions").json()] == ["2026-06-16"]  # the manual one
    monkeypatch.setattr(clock, "today", lambda: date(2026, 6, 16))
    assert client.get("/api/accounts").status_code == 200
    made = client.get("/api/contributions").json()
    assert [(c["date"], c["schedule_id"] is not None) for c in made] == [("2026-06-16", False), ("2026-06-16", True)]


def test_editing_a_schedule_regenerates_all_its_contributions(client, today):
    """A change applies to every contribution it made, past ones too; the manual ones stay as they are."""
    fund = _fund(client)
    manual = client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-02-01", "amount": 1}).json()
    s = client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule()).json()
    r = client.put(f"/api/schedules/{s['id']}", json=_schedule(amount=2000000, frequency="quarterly", day=31,
                                                                  start="2026-02-01", end="2026-05-31", note=None))
    assert r.status_code == 200
    made = client.get("/api/contributions").json()
    assert [(c["date"], c["amount"], c["note"]) for c in made if c["schedule_id"]] == [
        ("2026-03-02", 2000000, None), ("2026-06-01", 2000000, None)]  # both on a weekend: the Monday after
    assert [c["id"] for c in made if not c["schedule_id"]] == [manual["id"]]


def test_deleting_a_schedule_deletes_its_contributions(client, today):
    """Deleting a recurring contribution deletes every contribution it made, and nothing else."""
    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-02-01", "amount": 1})
    s = client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule()).json()
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule(day=20))
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 204
    made = client.get("/api/contributions").json()
    assert len(made) == 1 + 5 and all(c["schedule_id"] != s["id"] for c in made)
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 404
    # Deleting the account deletes its schedules
    client.delete(f"/api/accounts/{fund['id']}")
    assert client.get("/api/schedules").json() == []


def test_an_automatic_contribution_cant_be_changed_on_its_own(client, today):
    """Its contributions can't be edited or deleted one by one: the schedule is changed instead."""
    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule())
    c = client.get("/api/contributions").json()[0]
    assert client.put(f"/api/contributions/{c['id']}", json={"date": c["date"], "amount": 1}).status_code == 409
    assert client.delete(f"/api/contributions/{c['id']}").status_code == 409
    assert len(client.get("/api/contributions").json()) == 6


def test_schedules_are_validated(client, today):
    """Positive amounts only, a valid day for the frequency, an end not before the start, investment-like accounts."""
    fund = _fund(client)
    url = f"/api/accounts/{fund['id']}/schedules"
    for bad in (_schedule(amount=0), _schedule(amount=-100), _schedule(day=0), _schedule(day=32),
                _schedule(frequency="weekly", day=8), _schedule(frequency="daily"), _schedule(end="2025-12-31")):
        assert client.post(url, json=bad).status_code == 422, bad
    assert client.post(url, json=_schedule(frequency="weekly", start="1900-01-01")).status_code == 422  # too many
    assert client.post(url, json=_schedule(frequency="weekly", day=7, end=" ")).status_code == 201
    bank = client.post("/api/accounts", json={"name": "Bank", "type": "bank"}).json()
    assert client.post(f"/api/accounts/{bank['id']}/schedules", json=_schedule()).status_code == 422
    assert client.post("/api/accounts/999/schedules", json=_schedule()).status_code == 404
    assert client.put("/api/schedules/999", json=_schedule()).status_code == 404
    assert MAX_OCCURRENCES >= 52 * 50  # 50 years of weekly contributions fit


def test_an_account_with_schedules_keeps_an_investment_type(client, today):
    """Its type can't change to one without contributions while it has recurring contributions; archived, it goes on."""
    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule())
    assert client.patch(f"/api/accounts/{fund['id']}", json={"type": "bank"}).status_code == 409
    assert client.patch(f"/api/accounts/{fund['id']}", json={"type": "pension"}).status_code == 200
    assert client.patch(f"/api/accounts/{fund['id']}", json={"archived": True}).status_code == 200
    assert len(client.get("/api/contributions").json()) == 6


def test_json_export_has_the_schedules_and_import_makes_their_contributions_again(client, today, tmp_path):
    """The export has each recurring contribution, not the contributions it made; importing makes them again,
    a merge doesn't duplicate it, and an account that isn't investment-like can't have one."""
    import json

    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-01-02", "amount": 10000})
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule(end="2026-03-31"))
    data = client.get("/api/export/json").json()
    account = data["accounts"][0]
    assert account["contributions"] == [{"date": "2026-01-02", "amount": "1.00", "note": None}]
    assert account["recurring"] == [{"amount": "100.00", "frequency": "monthly", "day": 5, "start": "2026-01-01",
                                     "end": "2026-03-31", "note": "Monthly"}]

    def post(target, payload, mode):
        return target.post("/api/import/json", data={"mode": mode},
                           files={"file": ("b.json", json.dumps(payload).encode(), "application/json")})

    other = TestClient(create_app(Settings(data_dir=tmp_path / "other")))
    r = post(other, data, "replace")
    assert r.status_code == 200, r.text
    assert (r.json()["contributions_created"], r.json()["recurring_created"]) == (1, 1)
    assert [(c["date"], c["schedule_id"] is not None) for c in other.get("/api/contributions").json()] == [
        ("2026-01-02", False), ("2026-01-05", True), ("2026-02-05", True), ("2026-03-05", True)]
    again = post(other, data, "merge").json()
    assert again["recurring_created"] == 0 and "Fund: recurring contribution from 2026-01-01" in again["duplicates"]
    assert len(other.get("/api/contributions").json()) == 4
    # A bank account with a recurring contribution: the file is refused and nothing changes
    account["type"] = "bank"
    assert post(other, data, "replace").status_code == 422
    other.patch(f"/api/accounts/{other.get('/api/accounts').json()[0]['id']}", json={"name": "Fund"})
    bank = other.post("/api/accounts", json={"name": "Cash", "type": "bank"}).json()
    account.update(type="investment", name="Cash")
    assert post(other, data, "merge").status_code == 422
    assert other.get("/api/schedules", params={"account_id": bank["id"]}).json() == []
    assert len(other.get("/api/contributions").json()) == 4


def test_automatic_contributions_cover_the_balances(client, today):
    """Its contributions count as any other: a balance on the day of the first one isn't flagged as uncovered."""
    fund = _fund(client)
    client.post(f"/api/accounts/{fund['id']}/balances", json={"date": "2026-01-05", "amount": 1000000})
    assert client.get(f"/api/accounts/{fund['id']}").json()["uncovered_from"] == "2026-01-05"
    client.post(f"/api/accounts/{fund['id']}/schedules", json=_schedule())
    assert client.get(f"/api/accounts/{fund['id']}").json()["uncovered_from"] is None
