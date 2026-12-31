import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.fx import frankfurter
from app.main import create_app


class FakeRates:
    """Stands in for the exchange-rate service; records what it was asked."""

    def __init__(self, rate="0.9"):
        self.rate, self.calls, self.down = Decimal(rate), [], False

    def __call__(self, base, quote, day):
        self.calls.append((base, quote, day))
        if self.down:
            raise OSError("service down")
        return self.rate, day or date.today() - timedelta(days=1)


@pytest.fixture
def fx(tmp_path):
    rates = FakeRates()
    client = TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR"), fx_fetcher=rates))
    for name, currency, amount in (("Euros", "EUR", 1000), ("Dollars", "USD", 500)):
        a = client.post("/api/accounts", json={"name": name, "currency": currency}).json()
        client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2026-01-01", "amount": amount})
    return client, rates


def test_combined_total_fetches_once_a_day(fx):
    """The total in the default currency asks the rate once and stores it; refresh asks again."""
    client, rates = fx
    combined = client.get("/api/summary/combined").json()
    assert combined["currency"] == "EUR" and combined["total"] == 1450 and combined["missing"] == []
    assert [(r["base"], r["quote"], r["rate"], r["stale"]) for r in combined["rates"]] == [("USD", "EUR", 0.9, False)]
    client.get("/api/summary/combined")
    assert rates.calls == [("USD", "EUR", None)]  # stored: one call for the day

    rates.rate = Decimal("0.95")
    refreshed = client.post("/api/fx/refresh").json()
    assert refreshed["total"] == 1475 and len(rates.calls) == 2


def test_combined_total_converts_the_investments_part(fx):
    """The combined total also converts the part in investments (#250) at each currency's rate."""
    client, _ = fx
    a = client.post("/api/accounts", json={"name": "Fund", "currency": "USD", "type": "investment"}).json()
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2026-01-01", "amount": 1000})
    combined = client.get("/api/summary/combined").json()
    assert combined["total"] == 2350 and combined["available"] == 2350 and combined["available_later"] == 900


def test_todays_rate_is_asked_again_after_3_hours(fx, tmp_path, monkeypatch):
    """Today's rate is used for 3 hours, then asked again."""
    import sqlite3
    from datetime import datetime

    import app.fx

    class Noon(datetime):  # "3 hours ago" must stay on the same server day whenever the test runs
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(date.today(), datetime.min.time()).replace(hour=12)

    monkeypatch.setattr(app.fx, "datetime", Noon)
    datetime = Noon
    client, rates = fx
    client.get("/api/summary/combined")
    client.get("/api/summary/combined")
    assert len(rates.calls) == 1
    with sqlite3.connect(tmp_path / "balances.db") as db:  # stored 2 hours ago: still used
        db.execute("UPDATE fx_rates SET fetched_at = ?", ((datetime.now() - timedelta(hours=2)).isoformat(" "),))
    client.get("/api/summary/combined")
    assert len(rates.calls) == 1
    with sqlite3.connect(tmp_path / "balances.db") as db:  # 3 hours ago: asked again on the next visit
        db.execute("UPDATE fx_rates SET fetched_at = ?", ((datetime.now() - timedelta(hours=3, minutes=1)).isoformat(" "),))
    client.get("/api/summary/combined")
    assert len(rates.calls) == 2


def test_rate_for_a_past_day_is_stored_for_good(fx):
    """The rate of a past day is asked once and kept."""
    client, rates = fx
    day = "2025-06-02"
    assert client.get("/api/fx", params={"from": "usd", "to": "EUR", "date": day}).json()["rate"] == 0.9
    client.get("/api/fx", params={"from": "USD", "to": "EUR", "date": day})
    assert rates.calls == [("USD", "EUR", date(2025, 6, 2))]


def test_service_down_uses_the_last_rate_or_leaves_the_currency_out(fx):
    """With the rate service down, the last known rate is used, or the currency is left out."""
    client, rates = fx
    rates.down = True
    combined = client.get("/api/summary/combined").json()
    assert combined["total"] == 1000 and combined["missing"] == ["USD"]
    assert client.get("/api/fx", params={"from": "USD", "to": "EUR"}).status_code == 503

    rates.down = False
    client.get("/api/summary/combined")
    rates.down = True
    stale = client.post("/api/fx/refresh").json()
    assert stale["total"] == 1450 and stale["rates"][0]["stale"] is True


def test_only_the_currencies_and_date_are_sent(monkeypatch):
    """Amounts never leave the server: the request carries the two currencies and the date only."""
    seen = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"amount": 1.0, "base": "USD", "date": "2026-01-02", "rates": {"EUR": 0.91}}).encode()

    def urlopen(request, timeout):
        seen.append(request.full_url)
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    fetch = frankfurter("https://api.frankfurter.app/")
    assert fetch("USD", "EUR", date(2026, 1, 2)) == (Decimal("0.91"), date(2026, 1, 2))
    assert fetch("USD", "EUR", None)[0] == Decimal("0.91")
    assert seen == ["https://api.frankfurter.app/2026-01-02?from=USD&to=EUR", "https://api.frankfurter.app/latest?from=USD&to=EUR"]


def test_frankfurter_refusals_are_told_apart_from_failures(monkeypatch):
    """An HTTP 4xx answer or a missing rate is Refused; a server error is a plain failure."""
    import io
    import urllib.error

    from app.fx import Refused

    answers = []

    def urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "error", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    fetch = frankfurter("https://api.frankfurter.app")
    answers[:] = [404, {"date": "2026-01-02", "rates": {}}, 500]
    with pytest.raises(Refused):
        fetch("XXX", "EUR", None)
    with pytest.raises(Refused):
        fetch("USD", "XXX", None)
    with pytest.raises(urllib.error.HTTPError):
        fetch("USD", "EUR", None)


def test_converted_history_uses_todays_rate(tmp_path):
    """The chart in the default currency converts every date with today's rate."""
    rates = FakeRates("0.9")
    client = TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR"), fx_fetcher=rates))
    eur = client.post("/api/accounts", json={"name": "Euros", "currency": "EUR"}).json()
    usd = client.post("/api/accounts", json={"name": "Dollars", "currency": "USD"}).json()
    client.post(f"/api/accounts/{eur['id']}/balances", json={"date": "2026-01-01", "amount": 1000})
    client.post(f"/api/accounts/{usd['id']}/balances", json={"date": "2026-01-01", "amount": 500})
    client.post(f"/api/accounts/{eur['id']}/balances", json={"date": "2026-02-01", "amount": 1100})

    h = client.get("/api/history/converted").json()
    assert h["currency"] == "EUR" and h["dates"] == ["2026-01-01", "2026-02-01"]
    assert h["converted"] == ["USD"] and h["missing"] == [] and h["stale"] is False
    # The rate used, so the browser converts the contributions the same way (#148)
    assert h["rates"] == {"USD": 0.9}
    # 500 USD at today's 0.9 on both dates
    assert h["total"] == [1450, 1550] and h["available"] == [1450, 1550]
    dollars = next(a for a in h["accounts"] if a["name"] == "Dollars")
    assert dollars["currency"] == "USD" and dollars["values"] == [450, 450] and dollars["start"] == 450
    assert h["first_total"] == 1450
    # Only the currencies were sent, for today; the second load uses what is stored
    assert rates.calls == [("USD", "EUR", None)]
    client.get("/api/history/converted", params={"since": "2026-02-01"})
    assert len(rates.calls) == 1


def test_converted_history_with_the_service_down(tmp_path):
    """The converted chart leaves a currency out with no rate, and uses the stored one if any."""
    rates = FakeRates("0.9")
    client = TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR"), fx_fetcher=rates))
    usd = client.post("/api/accounts", json={"name": "Dollars", "currency": "USD"}).json()
    client.post(f"/api/accounts/{usd['id']}/balances", json={"date": "2026-01-01", "amount": 500})
    rates.down = True
    h = client.get("/api/history/converted").json()
    assert h["missing"] == ["USD"] and h["accounts"] == [] and h["total"] == [0]

    rates.down = False
    client.get("/api/history/converted")  # stores today's rate
    client.post(f"/api/accounts/{usd['id']}/balances", json={"date": "2026-03-01", "amount": 600})
    rates.down = True
    h = client.post("/api/fx/refresh")  # asks again: the service is down, the stored rate is used
    assert h.json()["rates"][0]["stale"] is True
    h = client.get("/api/history/converted").json()
    assert h["converted"] == ["USD"] and h["total"] == [450, 540]


def test_frankfurter_is_not_asked_again_for_an_hour_after_it_failed(monkeypatch):
    """After a network failure or a 5xx the service is skipped for an hour (no wait), unless retry() is called."""
    import io
    import urllib.error

    from app.fx import Refused, ServiceDown

    now, calls, answers = [0.0], [], []

    def urlopen(request, timeout):
        calls.append(timeout)
        answer = answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "error", {}, io.BytesIO(b"{}"))
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    fetch = frankfurter("https://api.frankfurter.app", clock=lambda: now[0])
    ok = {"date": "2026-01-02", "rates": {"EUR": 0.9}}
    answers[:] = [OSError("Network is unreachable"), ok, 503, ok, 404, ok]
    with pytest.raises(OSError):
        fetch("USD", "EUR", None)
    now[0] += 3599
    with pytest.raises(ServiceDown):
        fetch("GBP", "EUR", None)  # any pair: not sent
    assert calls == [5]
    now[0] += 1
    assert fetch("USD", "EUR", None)[0] == Decimal("0.9")  # an hour later it is asked again
    with pytest.raises(urllib.error.HTTPError):
        fetch("USD", "EUR", None)  # a server error also counts as down
    with pytest.raises(ServiceDown):
        fetch("USD", "EUR", None)
    fetch.retry()  # the refresh button
    assert fetch("USD", "EUR", None)[0] == Decimal("0.9")
    with pytest.raises(Refused):
        fetch("XXX", "EUR", None)  # a refusal: the service is up
    assert fetch("USD", "EUR", None)[0] == Decimal("0.9") and len(calls) == 6


def test_charts_do_not_wait_for_the_service_while_it_is_down(tmp_path, monkeypatch):
    """With the service down, one request finds out; the next ones use the stored rates at once until refresh."""
    import urllib.error

    tried = []

    def urlopen(request, timeout):
        tried.append(request.full_url)
        raise urllib.error.URLError(OSError("Network is unreachable"))

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    client = TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR", fx_url="https://fx.test")))
    for name, currency in (("Dollars", "USD"), ("Pounds", "GBP"), ("Euros", "EUR")):
        a = client.post("/api/accounts", json={"name": name, "currency": currency}).json()
        client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2026-01-01", "amount": 500})
    assert client.get("/api/history/converted").json()["missing"] == ["GBP", "USD"]
    client.get("/api/summary/combined")
    assert len(tried) == 1  # only the first request waited for the service
    client.post("/api/fx/refresh")
    assert len(tried) == 2  # the button asks again, once


def test_shared_rates_do_not_count_a_request_that_was_not_sent(tmp_path):
    """Multi-user: a skip while the service is down doesn't use up the daily limit."""
    from app.fx import ServiceDown, SharedRates

    def down(base, quote, day):
        raise ServiceDown("down")

    store = SharedRates(tmp_path / "rates.db", down, 5)
    with pytest.raises(ServiceDown):
        store.fetcher()("USD", "EUR", None)
    assert store.requests_today() == 0
