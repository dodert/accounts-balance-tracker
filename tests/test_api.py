def make_account(client, name="Bank", **extra):
    res = client.post("/api/accounts", json={"name": name, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def add(client, account_id, day, amount, note=None):
    res = client.post(f"/api/accounts/{account_id}/balances", json={"date": day, "amount": amount, "note": note})
    assert res.status_code == 201, res.text
    return res.json()


def test_health_and_about(client):
    """The health check, the app info and the main page answer."""
    assert client.get("/api/health").json()["status"] == "ok"
    about = client.get("/api/about").json()
    assert about["schema"] == "0011" and about["default_currency"] == "EUR" and about["auth"] is False
    page = client.get("/")
    assert page.status_code == 200 and "{{ASSET_VERSION}}" not in page.text


def test_account_crud(client):
    """Accounts can be created, edited, archived and deleted, with their fields checked."""
    account = make_account(client, "  Main  ", type="savings", institution="ING")
    assert account["name"] == "Main" and account["currency"] == "EUR" and account["balance"] is None
    assert client.post("/api/accounts", json={"name": "Main", "institution": "ING"}).status_code == 409
    assert client.post("/api/accounts", json={"name": "X", "currency": "euro"}).status_code == 422
    assert client.post("/api/accounts", json={"name": "X", "type": "nope"}).status_code == 422

    updated = client.patch(f"/api/accounts/{account['id']}", json={"currency": "usd", "institution": "", "archived": True}).json()
    assert updated["currency"] == "USD" and updated["institution"] is None and updated["archived"] is True
    assert client.get("/api/accounts", params={"archived": False}).json() == []
    assert len(client.get("/api/accounts").json()) == 1

    add(client, account["id"], "2026-01-01", 10)
    assert client.delete(f"/api/accounts/{account['id']}").status_code == 204
    assert client.get(f"/api/accounts/{account['id']}").status_code == 404
    assert client.get("/api/history").json()["dates"] == []


def test_balances_one_per_day(client):
    """An account has one balance per day: a second one that day replaces it."""
    account = make_account(client)
    add(client, account["id"], "2026-01-31", 100050)  # amounts in ten-thousandths: 10.005
    add(client, account["id"], "2026-02-28", 120000)
    again = add(client, account["id"], "2026-02-28", 125025, "bonus")  # same day: replaced
    balances = client.get(f"/api/accounts/{account['id']}/balances").json()
    assert [(b["date"], b["amount"]) for b in balances] == [("2026-02-28", 125025), ("2026-01-31", 100050)]
    assert again["note"] == "bonus"

    out = client.get(f"/api/accounts/{account['id']}").json()
    assert (out["balance"], out["balance_date"], out["previous_balance"]) == (125025, "2026-02-28", 100050)
    assert (out["first_balance"], out["first_date"]) == (100050, "2026-01-31")

    first = balances[1]["id"]
    assert client.patch(f"/api/balances/{first}", json={"date": "2026-02-28"}).status_code == 409
    assert client.patch(f"/api/balances/{first}", json={"amount": 999}).json()["amount"] == 999
    assert client.delete(f"/api/balances/{first}").status_code == 204
    assert client.delete(f"/api/balances/{first}").status_code == 404
    for wrong in (12.5, "1250", True, 5 * 10**15):  # a decimal, text, a boolean, past the largest amount
        assert client.post(f"/api/accounts/{account['id']}/balances", json={"date": "2026-01-01", "amount": wrong}).status_code == 422


def test_bulk_update(client):
    """Several balances can be saved at once for one date; bad or repeated accounts are refused."""
    a, b = make_account(client, "A"), make_account(client, "B")
    res = client.post("/api/balances/bulk", json={"date": "2026-03-01", "items": [
        {"account_id": a["id"], "amount": 100}, {"account_id": b["id"], "amount": -20}]})
    assert res.json() == {"created": 2, "updated": 0}
    res = client.post("/api/balances/bulk", json={"date": "2026-03-01", "items": [{"account_id": a["id"], "amount": 150}]})
    assert res.json() == {"created": 0, "updated": 1}
    assert client.post("/api/balances/bulk", json={"date": "2026-03-01", "items": [{"account_id": 999, "amount": 1}]}).status_code == 422
    dup = [{"account_id": a["id"], "amount": 1}] * 2
    assert client.post("/api/balances/bulk", json={"date": "2026-03-01", "items": dup}).status_code == 422
    assert client.get("/api/summary").json()[0]["total"] == 130


def test_summary_and_history(client):
    """The summary and the chart history add up the balances per currency and date."""
    bank = make_account(client, "Bank")
    broker = make_account(client, "Broker", type="investment")
    usd = make_account(client, "US", currency="USD")
    add(client, bank["id"], "2026-01-01", 1000)
    add(client, broker["id"], "2026-01-15", 500)
    add(client, bank["id"], "2026-02-01", 800)
    add(client, usd["id"], "2026-02-01", 50)

    summary = {c["currency"]: c for c in client.get("/api/summary").json()}
    assert summary["EUR"]["total"] == 1300 and summary["EUR"]["date"] == "2026-02-01"
    assert summary["EUR"]["previous_total"] == 1500 and summary["EUR"]["previous_date"] == "2026-01-15"
    assert summary["EUR"]["first_total"] == 1000 and summary["EUR"]["first_date"] == "2026-01-01"
    assert summary["USD"]["total"] == 50 and summary["USD"]["previous_total"] is None and summary["USD"]["first_total"] is None
    assert client.get("/api/currencies").json() == ["EUR", "USD"]

    h = client.get("/api/history", params={"currency": "eur"}).json()
    assert h["currency"] == "EUR"
    assert h["dates"] == ["2026-01-01", "2026-01-15", "2026-02-01"]
    assert h["total"] == [1000, 1500, 1300]
    values = {s["name"]: s["values"] for s in h["accounts"]}
    assert values == {"Bank": [1000, 1000, 800], "Broker": [None, 500, 500]}

    # A range keeps the balances recorded before it as the starting point
    h = client.get("/api/history", params={"currency": "EUR", "since": "2026-01-20"}).json()
    assert h["dates"] == ["2026-01-20", "2026-02-01"] and h["total"] == [1500, 1300]
    # Default currency of the chart: the one with most accounts
    assert client.get("/api/history").json()["currency"] == "EUR"


def test_archived_accounts_still_count_in_history(client):
    """Archived accounts still count in the history, not in the current summary."""
    old = make_account(client, "Old")
    add(client, old["id"], "2026-01-01", 300)
    add(client, old["id"], "2026-02-01", 0)
    client.patch(f"/api/accounts/{old['id']}", json={"archived": True})
    h = client.get("/api/history").json()
    assert h["total"] == [300, 0]
    assert client.get("/api/summary").json()[0]["accounts"] == 0


def test_cross_site_post_blocked(client):
    """Other websites can't change data; the app itself and plain clients can."""
    res = client.post("/api/accounts", json={"name": "X"}, headers={"sec-fetch-site": "cross-site"})
    assert res.status_code == 403
    # Same site but another origin (e.g. another app on the same host, another port): blocked too
    res = client.post("/api/accounts", json={"name": "X"}, headers={"sec-fetch-site": "same-site"})
    assert res.status_code == 403
    # Browsers without Sec-Fetch-Site: by the Origin they send
    for origin in ("http://evil.example", "http://testserver:9000", "null"):
        assert client.post("/api/accounts", json={"name": "X"}, headers={"origin": origin}).status_code == 403
    # The app itself, a link typed by the user and clients that send neither header still work
    assert client.post("/api/accounts", json={"name": "A"}, headers={"sec-fetch-site": "same-origin"}).status_code == 201
    assert client.post("/api/accounts", json={"name": "B"}, headers={"sec-fetch-site": "none"}).status_code == 201
    assert client.post("/api/accounts", json={"name": "C"}, headers={"origin": "http://testserver"}).status_code == 201
    assert client.post("/api/accounts", json={"name": "D"}).status_code == 201
    # Reading is never blocked
    assert client.get("/api/accounts", headers={"sec-fetch-site": "cross-site"}).status_code == 200


def test_account_notes_have_a_maximum_length(client):
    """Account notes are limited to 5000 characters."""
    assert client.post("/api/accounts", json={"name": "X", "notes": "a" * 5001}).status_code == 422
    account = make_account(client, "Y", notes="a" * 5000)
    assert client.patch(f"/api/accounts/{account['id']}", json={"notes": "b" * 5001}).status_code == 422


def test_account_names_are_unique_per_institution(client):
    """Two accounts can share a name only in different institutions."""
    ing = make_account(client, "Payroll", institution="ING")
    bbva = make_account(client, "Payroll", institution="BBVA")
    plain = make_account(client, "Payroll")
    assert len({ing["id"], bbva["id"], plain["id"]}) == 3
    assert client.post("/api/accounts", json={"name": "Payroll"}).status_code == 409
    assert client.post("/api/accounts", json={"name": "Payroll", "institution": "BBVA"}).status_code == 409
    assert client.patch(f"/api/accounts/{bbva['id']}", json={"institution": "ING"}).status_code == 409


def test_available_from(client):
    """Money not available yet (a future date) counts in the total, not in the available amount."""
    from datetime import date, timedelta

    future = (date.today() + timedelta(days=30)).isoformat()
    cash = make_account(client, "Cash")
    options = make_account(client, "Options", type="investment", available_from=future)
    vested = make_account(client, "Vested", available_from="2026-02-01")
    assert options["available_from"] == future
    for account, amount in ((cash, 100), (options, 1000), (vested, 50)):
        add(client, account["id"], "2026-01-01", amount)
    add(client, vested["id"], "2026-03-01", 60)

    summary = client.get("/api/summary").json()[0]
    assert summary["total"] == 1160 and summary["available"] == 160  # options not yet
    assert summary["first_total"] == 1150 and summary["first_available"] == 100

    h = client.get("/api/history").json()
    assert h["dates"] == ["2026-01-01", "2026-03-01"]
    assert h["total"] == [1150, 1160] and h["available"] == [100, 160]  # vested from 2026-02-01

    cleared = client.patch(f"/api/accounts/{options['id']}", json={"available_from": ""}).json()
    assert cleared["available_from"] is None
    assert client.get("/api/summary").json()[0]["available"] == 1160


def test_investments_are_available_later(client):
    """Investment and crypto balances are reported apart (available_later); pensions and locked ones are not."""
    from datetime import date, timedelta

    future = (date.today() + timedelta(days=30)).isoformat()
    accounts = {name: make_account(client, name, **extra) for name, extra in (
        ("Bank", {}), ("Fund", {"type": "investment"}), ("Coins", {"type": "crypto"}), ("Pension", {"type": "pension"}),
        ("Options", {"type": "investment", "available_from": future}))}
    for amount, account in zip((100, 2000, 300, 4000, 50000), accounts.values(), strict=True):
        add(client, account["id"], "2026-01-01", amount)
    summary = client.get("/api/summary").json()[0]
    assert summary["total"] == 56400 and summary["available"] == 6400 and summary["available_later"] == 2300


def test_contributions(client):
    """Contributions (negative: withdrawals) can be created, edited, listed and deleted, and go with their account."""
    a = client.post("/api/accounts", json={"name": "Fund", "type": "investment"}).json()
    r = client.post(f"/api/accounts/{a['id']}/contributions", json={"date": "2026-03-10", "amount": 1500000, "note": " "})
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["account_id"], c["date"], c["amount"], c["note"]) == (a["id"], "2026-03-10", 1500000, None)
    assert client.post(f"/api/accounts/{a['id']}/contributions", json={"date": "2026-03-10", "amount": 0}).status_code == 422
    assert client.post(f"/api/accounts/{a['id']}/contributions", json={"date": "2026-03-10", "amount": 1.5}).status_code == 422
    assert client.post("/api/accounts/999/contributions", json={"date": "2026-03-10", "amount": 1}).status_code == 404
    w = client.post(f"/api/accounts/{a['id']}/contributions", json={"date": "2026-01-01", "amount": -20000, "note": "out"}).json()
    c = client.put(f"/api/contributions/{c['id']}", json={"date": "2026-03-11", "amount": 1200000, "note": "monthly"}).json()
    assert (c["date"], c["amount"], c["note"]) == ("2026-03-11", 1200000, "monthly")
    # Oldest first
    assert [x["id"] for x in client.get("/api/contributions").json()] == [w["id"], c["id"]]
    assert client.get("/api/contributions", params={"account_id": 999}).json() == []
    assert client.put("/api/contributions/999", json={"date": "2026-03-11", "amount": 1}).status_code == 404
    assert client.delete(f"/api/contributions/{w['id']}").status_code == 204
    assert [x["id"] for x in client.get("/api/contributions").json()] == [c["id"]]
    # Deleting the account deletes its contributions
    client.delete(f"/api/accounts/{a['id']}")
    assert client.get("/api/contributions").json() == []


def test_milestones(client):
    """Milestones can be created, edited, listed and deleted, and go with their account."""
    a = client.post("/api/accounts", json={"name": "Savings"}).json()
    r = client.post(f"/api/accounts/{a['id']}/milestones", json={"date": "2026-03-10", "amount": 1250000, "description": "  New car "})
    assert r.status_code == 201
    m = r.json()
    assert (m["account_id"], m["date"], m["amount"], m["description"]) == (a["id"], "2026-03-10", 1250000, "New car")
    assert client.post(f"/api/accounts/{a['id']}/milestones", json={"date": "2026-03-10", "amount": 1, "description": " "}).status_code == 422
    assert client.post("/api/accounts/999/milestones", json={"date": "2026-03-10", "amount": 1, "description": "x"}).status_code == 404

    m = client.put(f"/api/milestones/{m['id']}", json={"date": "2026-03-11", "amount": 12000, "description": "Car"}).json()
    assert (m["date"], m["amount"], m["description"]) == ("2026-03-11", 12000, "Car")
    assert [x["id"] for x in client.get("/api/milestones").json()] == [m["id"]]
    assert client.get("/api/milestones", params={"account_id": 999}).json() == []

    assert client.delete(f"/api/milestones/{m['id']}").status_code == 204
    assert client.get("/api/milestones").json() == []
    # Deleting the account deletes its milestones
    client.post(f"/api/accounts/{a['id']}/milestones", json={"date": "2026-03-10", "amount": 1, "description": "x"})
    client.delete(f"/api/accounts/{a['id']}")
    assert client.get("/api/milestones").json() == []


def test_accounts_show_last_previous_and_first_balance(client):
    """Each account shows its last, previous and first balance."""
    ids = [client.post("/api/accounts", json={"name": n}).json()["id"] for n in ("None", "One", "Three")]
    client.post(f"/api/accounts/{ids[1]}/balances", json={"date": "2026-01-31", "amount": 10})
    for day, amount in [("2026-03-31", 30), ("2026-01-31", 10), ("2026-02-28", 20)]:
        client.post(f"/api/accounts/{ids[2]}/balances", json={"date": day, "amount": amount})
    got = {a["name"]: (a["balance"], a["balance_date"], a["previous_balance"], a["previous_date"], a["first_balance"], a["first_date"])
           for a in client.get("/api/accounts").json()}
    assert got == {"None": (None, None, None, None, None, None),
                   "One": (10, "2026-01-31", None, None, None, None),
                   "Three": (30, "2026-03-31", 20, "2026-02-28", 10, "2026-01-31")}
    assert client.get(f"/api/accounts/{ids[2]}").json()["previous_balance"] == 20


def test_the_page_loads_its_modules_by_version(client):
    """The page loads its JavaScript modules from an address with the app's version in it."""
    version = client.get("/api/about").json()["version"]
    assert f'src="/static/v/{version}/js/main.js"' in client.get("/").text
    module = client.get(f"/static/v/{version}/js/main.js")
    assert module.status_code == 200 and "javascript" in module.headers["content-type"]
    assert client.get(f"/static/v/{version}/js/nothing.js").status_code == 404


def test_amounts_travel_as_exact_integer_ten_thousandths(client):
    """Amounts go in and out of the API as integer ten-thousandths, exact up to the largest one allowed."""
    a, b = make_account(client, "A"), make_account(client, "B")
    largest = 5 * 10**15 - 1  # 499,999,999,999.9999
    add(client, a["id"], "2026-01-01", largest)
    add(client, b["id"], "2026-01-01", 1000)  # 0.1
    add(client, b["id"], "2026-02-01", 3000)  # 0.3: 0.1 + 0.2 in floats is 0.30000000000000004
    out = client.get(f"/api/accounts/{a['id']}").json()
    assert out["balance"] == largest and isinstance(out["balance"], int)
    total = client.get("/api/summary").json()[0]
    assert (total["total"], total["previous_total"]) == (largest + 3000, largest + 1000)
    assert all(isinstance(v, int) for v in client.get("/api/history").json()["total"])
    add(client, b["id"], "2026-03-01", 12345)  # 1.2345: four decimals are kept
    assert client.get(f"/api/accounts/{b['id']}").json()["balance"] == 12345
    schemas = client.app.openapi()["components"]["schemas"]  # the API docs say so
    assert schemas["BalanceIn"]["properties"]["amount"]["type"] == "integer"
    assert schemas["BalanceOut"]["properties"]["amount"]["type"] == "integer"


def test_an_investment_account_worth_something_before_its_first_contribution_is_flagged(client):
    """uncovered_from: an investment-like account's first balance (not 0) dated before its first contribution."""
    fund = client.post("/api/accounts", json={"name": "Fund", "type": "investment"}).json()
    bank = client.post("/api/accounts", json={"name": "Bank", "type": "bank"}).json()
    for account in (fund, bank):
        client.post(f"/api/accounts/{account['id']}/balances", json={"date": "2026-01-01", "amount": 0})
        client.post(f"/api/accounts/{account['id']}/balances", json={"date": "2026-02-01", "amount": 1000000})

    def flagged():
        return {a["name"]: a["uncovered_from"] for a in client.get("/api/accounts").json()}

    assert flagged() == {"Fund": "2026-02-01", "Bank": None}  # a 0 balance needs nothing; a bank account never
    client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-02-05", "amount": 1000000})
    assert flagged()["Fund"] == "2026-02-01"
    client.post(f"/api/accounts/{fund['id']}/contributions", json={"date": "2026-02-01", "amount": 10000})
    assert flagged()["Fund"] is None
    assert client.get(f"/api/accounts/{fund['id']}").json()["uncovered_from"] is None
    # Granted shares (an "available from" date, e.g. unvested stock options) need no contribution
    options = client.post("/api/accounts", json={"name": "Options", "type": "investment", "available_from": "2027-01-01"}).json()
    client.post(f"/api/accounts/{options['id']}/balances", json={"date": "2026-01-01", "amount": 1000000})
    assert flagged()["Options"] is None
