import pytest

from app.csv_io import parse_amount


@pytest.mark.parametrize("text, decimal, amount", [
    ("1.234", ",", "1234.0000"), ("1,234", ".", "1234.0000"), ("12.500", ",", "12500.0000"),
    ("12,500", ".", "12500.0000"), ("1.234,56", ",", "1234.5600"), ("1,234.56", ".", "1234.5600"),
    ("1234.56", ".", "1234.5600"), ("-50", ",", "-50.0000"), ("12,5 €", ",", "12.5000"), ("1,2345", ",", "1.2345"),
    ("1.2345", ".", "1.2345"), ("1.234.567,89995", ",", "1234567.9000"),
    ("0,00005", ",", "0.0001"), ("0.00005", ".", "0.0001"),  # past 4 decimals: half up, as the page
])
def test_parse_amount(text, decimal, amount):
    """Amounts are read with the decimal separator given; the other one groups thousands."""
    assert str(parse_amount(text, decimal)) == amount


@pytest.mark.parametrize("text, decimal", [("1,234.56", ","), ("1.234,56", "."), ("12.50", ","), ("1,5", "."),
                                           ("1.2.3", ","), ("abc", "."), ("-", ","),
                                           ("500000000000", ".")])  # past the largest amount
def test_parse_amount_that_does_not_fit_the_separator_is_an_error(text, decimal):
    """An amount that doesn't fit the decimal separator given is an error."""
    with pytest.raises(ValueError, match="invalid amount"):
        parse_amount(text, decimal)


def test_import_reads_amounts_with_the_separator_sent(client):
    """The CSV import reads amounts with the decimal separator sent (a point when none) and names bad lines."""
    csv = b"account,date,amount\nA,2026-01-31,1.234\nA,2026-02-28,\"1.234,56\"\nA,2026-03-31,\"1,234.56\"\n"
    bad = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")}, data={"decimal": ","})
    assert bad.status_code == 422 and "Line 4: invalid amount '1,234.56' (decimal separator ',')" in bad.json()["detail"]
    assert client.get("/api/accounts").json() == []  # a file with an error changes nothing
    comma = client.post("/api/import/csv", files={"file": ("a.csv", csv.rsplit(b"A,2026-03-31", 1)[0], "text/csv")},
                        data={"decimal": ","}).json()
    assert comma["balances_created"] == 2
    balances = {b["date"]: b["amount"] for b in client.get("/api/accounts/1/balances").json()}
    assert balances == {"2026-01-31": 12340000, "2026-02-28": 12345600}  # ten-thousandths

    csv = b"account,date,amount\nB,2026-01-31,\"1,234\"\nB,2026-02-28,1234.5\n"
    point = client.post("/api/import/csv", files={"file": ("b.csv", csv, "text/csv")}).json()
    assert point["balances_created"] == 2
    assert client.post("/api/import/csv", files={"file": ("b.csv", csv, "text/csv")},
                       data={"decimal": ";"}).status_code == 422


def test_import_with_errors_changes_nothing(client):
    """A CSV file with any bad line is refused whole and lists the lines (#221)."""
    csv = (
        "cuenta;tipo;moneda;fecha;saldo;nota\n"
        "ING;savings;EUR;31/01/2026;1.000,50;\n"
        ";;;2026-02-28;1;\n"
        "ING;;;2026-13-01;5;\n"
        "Bad;weird;;2026-02-01;5;\n"
        "ING;;;31/01/2026;7;\n"
    ).encode("cp1252")
    res = client.post("/api/import/csv", files={"file": ("b.csv", csv, "text/csv")}, data={"decimal": ","})
    detail = res.json()["detail"]
    assert res.status_code == 422 and detail.startswith("Nothing was imported")
    assert [line.split(":")[0] for line in detail.splitlines()[1:]] == ["Line 3", "Line 4", "Line 5", "Line 6"]
    assert "two balances on 2026-01-31" in detail
    assert client.get("/api/accounts").json() == []


def test_import_replaces_the_balances_of_the_accounts_in_the_file(client):
    """A CSV import creates accounts, and replaces every balance of the accounts in it; others are untouched (#221)."""
    csv = (
        "cuenta;tipo;moneda;fecha;saldo;nota\n"
        "ING;savings;EUR;31/01/2026;1.000,50;\n"
        "ING;savings;EUR;2026-02-28;1200;nómina\n"
        "Broker;investment;;2026-02-28;300;\n"
        "\n"
    ).encode("cp1252")
    res = client.post("/api/import/csv", files={"file": ("b.csv", csv, "text/csv")}, data={"decimal": ","}).json()
    assert res == {"accounts_created": 2, "accounts_replaced": 0, "balances_deleted": 0, "balances_created": 3}
    accounts = {a["name"]: a for a in client.get("/api/accounts").json()}
    assert accounts["ING"]["type"] == "savings" and accounts["Broker"]["currency"] == "EUR"
    broker = accounts["Broker"]["id"]
    client.post(f"/api/accounts/{broker}/contributions", json={"date": "2026-02-01", "amount": 2000000})
    client.post(f"/api/accounts/{broker}/milestones", json={"date": "2026-02-01", "amount": 10000, "description": "x"})

    again = client.post("/api/import/csv", files={"file": ("b.csv", b"account,date,amount\ning,2026-03-31,1400\nbroker,2026-03-31,0\n", "text/csv")}).json()
    assert again == {"accounts_created": 0, "accounts_replaced": 2, "balances_deleted": 3, "balances_created": 2}
    ing = client.get(f"/api/accounts/{accounts['ING']['id']}/balances").json()
    assert [(b["date"], b["amount"]) for b in ing] == [("2026-03-31", 14000000)]
    # Only balances: the account's contributions and milestones stay
    assert len(client.get(f"/api/accounts/{broker}/contributions").json()) == 1
    assert len(client.get(f"/api/accounts/{broker}/milestones").json()) == 1

    # An account not in the file keeps its balances
    other = client.post("/api/accounts", json={"name": "Other"}).json()
    client.post(f"/api/accounts/{other['id']}/balances", json={"date": "2026-01-01", "amount": 10000})
    client.post("/api/import/csv", files={"file": ("c.csv", b"account,date,amount\nING,2026-04-30,1\n", "text/csv")})
    assert len(client.get(f"/api/accounts/{other['id']}/balances").json()) == 1


def test_import_makes_a_backup_before_replacing(tmp_path):
    """A CSV import copies the database before it changes anything, and not when the file is refused (#221)."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    client = TestClient(create_app(Settings(data_dir=tmp_path)))
    backups = lambda: list(tmp_path.rglob("*before-import*"))  # noqa: E731
    client.post("/api/import/csv", files={"file": ("a.csv", b"account,date,amount\nA,bad,1\n", "text/csv")})
    assert backups() == []
    client.post("/api/import/csv", files={"file": ("a.csv", b"account,date,amount\nA,2026-01-31,1\n", "text/csv")})
    assert len(backups()) == 1


def test_export_round_trip(client, tmp_path):
    """A CSV export imported into another database gives the same accounts and balances."""
    a = client.post("/api/accounts", json={"name": "Cash, wallet", "type": "cash", "available_from": "2027-01-01"}).json()
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2026-01-01", "amount": 125000, "note": "x"})
    res = client.get("/api/export/csv")
    assert res.headers["content-disposition"].startswith("attachment")
    assert res.text.splitlines() == ["account,type,currency,institution,date,amount,note,available_from", '"Cash, wallet",cash,EUR,,2026-01-01,12.50,x,2027-01-01']

    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    other = TestClient(create_app(Settings(data_dir=tmp_path / "other")))
    out = other.post("/api/import/csv", files={"file": ("e.csv", res.content, "text/csv")}).json()
    assert (out["accounts_created"], out["balances_created"]) == (1, 1)
    copy = other.get("/api/accounts").json()[0]
    assert copy["type"] == "cash" and copy["available_from"] == "2027-01-01"


def test_export_and_import_keep_four_decimals(client, tmp_path):
    """A balance with four decimals is exported as such and imported back without losing them."""
    a = client.post("/api/accounts", json={"name": "Fund"}).json()
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2026-01-01", "amount": 12345})  # 1.2345
    row = client.get("/api/export/csv").text.splitlines()[1]
    assert ",2026-01-01,1.2345," in row

    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    other = TestClient(create_app(Settings(data_dir=tmp_path / "other")))
    other.post("/api/import/csv", files={"file": ("e.csv", client.get("/api/export/csv").content, "text/csv")})
    assert other.get("/api/accounts").json()[0]["balance"] == 12345


def test_import_rejects_files_without_required_columns(client):
    """A CSV without the required columns is refused."""
    res = client.post("/api/import/csv", files={"file": ("x.csv", b"foo,bar\n1,2\n", "text/csv")})
    assert res.status_code == 422 and "account" in res.json()["detail"]


def test_import_finds_accounts_by_name_and_institution(client):
    """The CSV import matches accounts by name and institution."""
    csv = (
        b"account,institution,date,amount\n"
        b"Payroll,ING,2026-01-31,100\n"
        b"Payroll,BBVA,2026-01-31,200\n"
        b"payroll,bbva,2026-02-28,250\n"
        b"Payroll,,2026-02-28,1\n"
    )
    res = client.post("/api/import/csv", files={"file": ("b.csv", csv, "text/csv")})
    assert res.status_code == 422 and "Line 5: there are several accounts named 'Payroll'" in res.json()["detail"]
    res = client.post("/api/import/csv", files={"file": ("b.csv", csv.rsplit(b"Payroll,,", 1)[0], "text/csv")}).json()
    assert (res["accounts_created"], res["balances_created"]) == (2, 3)
    balances = {a["institution"]: a["balance"] for a in client.get("/api/accounts").json()}
    assert balances == {"ING": 1000000, "BBVA": 2500000}  # ten-thousandths

    # Without an institution column, a name that is unique still matches its account
    res = client.post("/api/import/csv", files={"file": ("c.csv", b"account,date,amount\nSolo,2026-01-31,5\nSolo,2026-02-28,6\n", "text/csv")}).json()
    assert (res["accounts_created"], res["balances_created"]) == (1, 2)



def test_export_neutralizes_formulas_and_import_reads_them_back(client):
    """Texts that a spreadsheet would run as formulas are made safe on export and read back on import."""
    account = client.post("/api/accounts", json={"name": "=HYPERLINK(\"http://x\")", "institution": "@bank"}).json()
    client.post(f"/api/accounts/{account['id']}/balances", json={"date": "2026-01-31", "amount": -4500000, "note": "+1 call"})
    text = client.get("/api/export/csv").text
    row = text.splitlines()[1]
    assert row.startswith("\"'=HYPERLINK(") and ",'@bank," in row and ",'+1 call," in row
    assert ",-450.00," in row  # amounts are numbers, left as they are

    # Imported back, the same account is found and the texts are as they were
    res = client.post("/api/import/csv", files={"file": ("e.csv", text.encode(), "text/csv")}).json()
    assert (res["accounts_created"], res["accounts_replaced"], res["balances_created"]) == (0, 1, 1)
    balances = client.get(f"/api/accounts/{account['id']}/balances").json()
    assert balances[0]["note"] == "+1 call"
    # A name that only starts with a quote keeps it
    from app.csv_io import unsafe_text
    assert unsafe_text("'quoted") == "'quoted"



def test_import_finds_accounts_it_created_and_existing_ones_by_name(client):
    """Rows naming an account created earlier in the file, or an existing one, in any case, use that account (#172)."""
    client.post("/api/accounts", json={"name": "Savings", "currency": "EUR"})
    csv = (b"account,institution,date,amount\nNew,,2026-01-31,1\nNEW,,2026-02-28,2\nsavings,,2026-01-31,3\n"
           b"Fund,Bank A,2026-01-31,4\nFund,Bank B,2026-01-31,5\nfund,bank a,2026-02-28,6\n")
    res = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")}).json()
    assert res["accounts_created"] == 3 and res["balances_created"] == 6
    accounts = {(a["name"], a["institution"]): a["id"] for a in client.get("/api/accounts").json()}
    assert len(accounts) == 4
    count = lambda key: len(client.get(f"/api/accounts/{accounts[key]}/balances").json())  # noqa: E731
    assert count(("New", None)) == 2 and count(("Savings", None)) == 1
    assert count(("Fund", "Bank A")) == 2 and count(("Fund", "Bank B")) == 1


def test_import_refuses_a_file_with_too_many_new_accounts(client, monkeypatch):
    """A CSV file that would create more than MAX_NEW_ACCOUNTS accounts is refused whole (#172)."""
    import app.csv_io as csv_io
    monkeypatch.setattr(csv_io, "MAX_NEW_ACCOUNTS", 3)
    csv = b"account,date,amount\nA,2026-01-31,1\nB,2026-01-31,1\nC,2026-01-31,1\nA,2026-02-28,1\nD,2026-01-31,1\n"
    res = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")})
    assert res.status_code == 422 and "more than 3 accounts" in res.json()["detail"]
    assert client.get("/api/accounts").json() == []  # nothing stored


def test_preview_lists_the_accounts_and_changes_nothing(client):
    """The preview lists the file's accounts with what they have now and what the file brings; nothing changes (#221)."""
    a = client.post("/api/accounts", json={"name": "A", "institution": "Bank"}).json()
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2025-01-01", "amount": 10000})
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2025-06-30", "amount": 20000})
    csv = b"account,institution,date,amount\nA,Bank,2026-02-28,1\nB,,2026-01-31,2\nA,Bank,2026-01-31,3\n"
    res = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")}, data={"preview": "true"}).json()
    assert res["accounts"] == [
        {"number": 0, "name": "A", "institution": "Bank", "account_id": a["id"], "new": False, "balances_now": 2,
         "first_now": "2025-01-01", "last_now": "2025-06-30", "balances_in_file": 2, "first_in_file": "2026-01-31",
         "last_in_file": "2026-02-28"},
        {"number": 1, "name": "B", "institution": None, "account_id": None, "new": True, "balances_now": 0,
         "first_now": None, "last_now": None, "balances_in_file": 1, "first_in_file": "2026-01-31",
         "last_in_file": "2026-01-31"}]
    assert len(client.get("/api/accounts").json()) == 1
    assert len(client.get(f"/api/accounts/{a['id']}/balances").json()) == 2


def test_import_only_the_chosen_accounts(client):
    """Only the accounts chosen in the preview are imported; the others keep what they had (#221)."""
    a = client.post("/api/accounts", json={"name": "A"}).json()
    client.post(f"/api/accounts/{a['id']}/balances", json={"date": "2025-01-01", "amount": 10000})
    csv = b"account,date,amount\nA,2026-01-31,1\nB,2026-01-31,2\nC,2026-01-31,3\n"
    res = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")}, data={"accounts": "2"}).json()
    assert res == {"accounts_created": 1, "accounts_replaced": 0, "balances_deleted": 0, "balances_created": 1}
    assert sorted(x["name"] for x in client.get("/api/accounts").json()) == ["A", "C"]
    assert [b["date"] for b in client.get(f"/api/accounts/{a['id']}/balances").json()] == ["2025-01-01"]
    bad = client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")}, data={"accounts": "7"})
    assert bad.status_code == 422 and "Unknown accounts" in bad.json()["detail"]
