from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi.testclient import TestClient

from app.config import Settings
from app.demo import COOKIE, SAMPLES, month_starts
from app.main import create_app


def test_month_starts():
    """The demo's month helper gives the first day of the last months."""
    assert month_starts(date(2026, 2, 15), 3) == [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)]


def test_demo_never_touches_real_data(client):
    """The demo uses its own sample data and never reads or changes the real data."""
    real = client.post("/api/accounts", json={"name": "My real account", "currency": "EUR"}).json()
    client.post(f"/api/accounts/{real['id']}/balances", json={"date": "2026-01-01", "amount": 123456})
    assert client.get("/api/about").json()["demo"] is False

    assert client.post("/api/demo?lang=es").status_code == 204
    assert len(client.cookies.get(COOKIE)) > 10  # this browser's own demo
    assert client.get("/api/about").json()["demo"] is True
    demo_accounts = client.get("/api/accounts").json()
    assert len(demo_accounts) == len(SAMPLES)
    assert "My real account" not in {a["name"] for a in demo_accounts}
    assert "1234.56" not in client.get("/api/export/csv").text

    # Changes in demo mode stay in the demo database
    client.delete(f"/api/accounts/{demo_accounts[0]['id']}")
    client.post("/api/accounts", json={"name": "Made in the demo", "currency": "EUR"})

    assert client.delete("/api/demo").status_code == 204
    assert client.get("/api/about").json()["demo"] is False
    accounts = client.get("/api/accounts").json()
    assert [a["name"] for a in accounts] == ["My real account"]
    assert accounts[0]["balance"] == 123456


def test_demo_covers_the_features(client):
    """The demo data shows every feature (currencies, locked money, loans, archived...)."""
    client.post("/api/demo?lang=en")
    accounts = client.get("/api/accounts").json()
    by_institution = {}
    for a in accounts:
        by_institution.setdefault(a["institution"], []).append(a)
    assert max(len(v) for v in by_institution.values()) >= 3          # several accounts per institution
    assert {a["currency"] for a in accounts} == {"EUR", "USD"}        # more than one currency
    assert any(a["available_from"] and a["available_from"] > date.today().isoformat() for a in accounts)  # locked
    assert any(a["type"] == "loan" and a["balance"] < 0 for a in accounts)
    assert any(a["archived"] and a["balance"] == 0 for a in accounts)
    summary = {c["currency"]: c for c in client.get("/api/summary").json()}
    assert summary["USD"]["available"] < summary["USD"]["total"]
    history = client.get("/api/history?currency=EUR").json()
    assert len(history["dates"]) >= 12
    # Investment accounts with contributions: what was put in, below what they are worth now
    contributions = client.get("/api/contributions").json()
    for a in (a for a in accounts if a["type"] in ("investment", "pension") and a["name"] != "Stock options"):
        put_in = sum(c["amount"] for c in contributions if c["account_id"] == a["id"])
        assert 0 < put_in < a["balance"], a["name"]
    # A recurring contribution (#208): the index fund's monthly ones, made by it since its second month
    [recurring] = client.get("/api/schedules").json()
    fund = next(a for a in accounts if a["name"] == "Index fund")
    assert (recurring["account_id"], recurring["frequency"], recurring["day"]) == (fund["id"], "monthly", 1)
    made = [c for c in contributions if c["schedule_id"] == recurring["id"]]
    assert len(made) >= 12 and all(c["note"] == "Monthly transfer" for c in made)
    # A mortgage with a discount and a past prepayment of each kind, one with a fee; and a car loan with its APR, both
    # charged to an account (#232)
    loans = {m["kind"]: m for m in client.get("/api/mortgages").json()}
    names = {a["id"]: a["name"] for a in accounts}
    mortgage, car = loans["mortgage"], loans["car"]
    assert mortgage["discount"] > 0 and names[mortgage["account_id"]] == "Salary account"
    assert car["apr"] > car["rate"] and names[car["account_id"]] == "Current account"
    schedule = client.get(f"/api/mortgages/{mortgage['id']}/schedule").json()
    assert {p["mode"] for p in schedule["prepayments"]} == {"reduce_term", "reduce_payment"}
    assert schedule["totals"]["fees_paid"] > 0 and 0 < schedule["totals"]["installments_paid"] < len(schedule["rows"])
    # An account that rises and then falls, but ends above its start: the orange chart background (#104)
    bitcoin = next(a for a in history["accounts"] if a["name"] == "Bitcoin")
    values = [v for v in bitcoin["values"] if v is not None]
    peak = values.index(max(values))
    assert values[-1] > values[0] and 0 < peak < len(values) // 2
    assert all(b < a for a, b in zip(values[peak:-1], values[peak + 1:], strict=True))


def test_demo_reset_undoes_changes(client):
    """Resetting the demo brings back the original sample data."""
    client.post("/api/demo")
    first = client.get("/api/accounts").json()[0]
    client.delete(f"/api/accounts/{first['id']}")
    assert len(client.get("/api/accounts").json()) == len(SAMPLES) - 1
    assert client.post("/api/demo/reset").status_code == 204
    assert len(client.get("/api/accounts").json()) == len(SAMPLES)


def test_each_browser_has_its_own_demo(client):
    """In single-user mode too, each browser's demo is its own: changes and resets don't reach the others."""
    other = TestClient(client.app)
    client.post("/api/demo")
    other.post("/api/demo")
    assert client.cookies.get(COOKIE) != other.cookies.get(COOKIE)
    first = client.get("/api/accounts").json()[0]
    client.delete(f"/api/accounts/{first['id']}")
    other.post("/api/accounts", json={"name": "Only in the other demo", "currency": "EUR"})
    assert len(client.get("/api/accounts").json()) == len(SAMPLES) - 1
    assert "Only in the other demo" not in {a["name"] for a in client.get("/api/accounts").json()}
    assert len(other.get("/api/accounts").json()) == len(SAMPLES) + 1
    other.post("/api/demo/reset")
    assert len(other.get("/api/accounts").json()) == len(SAMPLES)
    assert len(client.get("/api/accounts").json()) == len(SAMPLES) - 1  # not reset


def test_leaving_the_demo_forgets_it(client):
    """Leaving the demo deletes that browser's sample data; an old shared-demo cookie is not demo mode."""
    client.post("/api/demo")
    visitor = client.cookies.get(COOKIE)
    client.delete("/api/demo")
    client.cookies.set(COOKIE, visitor)  # the same cookie again: that demo is gone
    assert client.get("/api/about").json()["demo"] is False
    client.cookies.set(COOKIE, "1")  # the cookie of the shared demo of older versions
    assert client.get("/api/about").json()["demo"] is False


def test_an_ended_demo_never_reaches_the_real_data(client):
    """Requests with the cookie of a demo the server forgot are refused and change no real data (#175)."""
    real = client.post("/api/accounts", json={"name": "My real account", "currency": "EUR"}).json()
    client.post("/api/demo")
    visitor = client.cookies.get(COOKIE)
    client.app.state.visitor_demos.stop(visitor)  # forgotten, as after an hour unused
    client.cookies.set(COOKIE, visitor)
    for method, path in (("get", "/api/accounts"), ("delete", f"/api/accounts/{real['id']}"),
                         ("patch", f"/api/accounts/{real['id']}")):
        res = client.request(method.upper(), path, json={"name": "Renamed"} if method == "patch" else None)
        assert res.status_code == 409 and res.headers["X-Demo-Ended"] == "1"
    about = client.get("/api/about")
    assert about.status_code == 200 and about.json()["demo"] is False
    # Cleared, so the reloaded page is out of demo mode
    assert any(c.startswith(f'{COOKIE}=""') for c in about.headers.get_list("set-cookie"))
    client.cookies.clear()
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["My real account"]


def test_reset_needs_demo_mode(client):
    """Resetting the demo outside demo mode is refused."""
    assert client.post("/api/demo/reset").status_code == 409


def test_demo_link(client):
    """The /demo link starts the demo in the given language."""
    response = client.get("/demo?lang=es", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert client.get("/api/about").json()["demo"] is True
    assert any(a["name"] == "Hipoteca" for a in client.get("/api/accounts").json())


def test_demo_needs_login(tmp_path):
    """With a login set, the demo needs it too (single-user mode)."""
    app = create_app(Settings(data_dir=tmp_path, auth_username="u", auth_password="p"))
    with TestClient(app) as c:
        assert c.post("/api/demo").status_code == 401
        assert c.get("/demo", follow_redirects=False).headers["location"] == "/login"


def test_demo_combined_total_in_default_currency(tmp_path):
    """The demo's total in the default currency asks only for the exchange rate."""
    asked = []

    def fetch(base, quote, day):
        asked.append((base, quote, day))
        return Decimal("0.9"), date.today()

    with TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR"), fx_fetcher=fetch)) as c:
        c.post("/api/demo")
        combined = c.get("/api/summary/combined").json()
        summary = {s["currency"]: s for s in c.get("/api/summary").json()}
    assert combined["missing"] == []
    expected = summary["EUR"]["total"] + summary["USD"]["total"] * Decimal("0.9")  # in cents
    assert combined["total"] == int(expected.to_integral_value(ROUND_HALF_UP))
    assert asked == [("USD", "EUR", None)]  # only the currencies are asked for, never amounts


def test_demo_combined_total_offline(tmp_path):
    """The demo's combined total works without network, with its sample rate."""
    def offline(base, quote, day):
        raise OSError("no network")

    with TestClient(create_app(Settings(data_dir=tmp_path, default_currency="EUR"), fx_fetcher=offline)) as c:
        c.post("/api/demo")
        combined = c.get("/api/summary/combined").json()
    assert combined["missing"] == [] and combined["rates"][0]["stale"] is True


def test_demo_cookies_only_carry_values_made_by_the_app(client):
    """The demo's language cookie is only en or es, and an existing demo keeps its id."""
    client.post("/api/demo?lang=es")
    visitor = client.cookies["abt_demo"]
    assert client.cookies["abt_demo_lang"] == "es"
    client.cookies.clear()
    client.cookies.set("abt_demo", visitor)
    client.cookies.set("abt_demo_lang", "zz<script>")
    res = client.post("/api/demo/reset")
    assert res.status_code == 204 and res.cookies["abt_demo_lang"] == "en"
    res = client.get("/demo?lang=es", follow_redirects=False)
    assert "abt_demo" not in res.cookies and res.cookies["abt_demo_lang"] == "es"  # the same demo, no new id
