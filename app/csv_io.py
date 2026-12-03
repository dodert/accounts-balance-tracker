"""CSV export and import of balances: one row per account and date.

Columns: account, type, currency, institution, date, amount, note, available_from. The import also
takes the Spanish names (cuenta, tipo, moneda, entidad, fecha, saldo, nota, disponible_desde) and
only needs account, date and amount; available_from is only used when an account is created. The decimal
separator of the amounts is given with the file (a point by default, as in the export): with a comma, "1.234,56"
and "1.234"; with a point, "1,234.56" and "1,234". Dates YYYY-MM-DD or DD/MM/YYYY.

An account is found by its name and institution (names are unique per institution). Without an
institution in the row, an account with that name is used if there is only one, or the one without
an institution. The import replaces all the balances of the accounts in the file (#221); the JSON file is the full
copy that merges or replaces everything.
"""
import csv
import io
import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .models import Account, AccountType, Balance
from .schemas import MAX_AMOUNT, UNIT, amount_text

COLUMNS = ["account", "type", "currency", "institution", "date", "amount", "note", "available_from"]
ALIASES = {
    "account": "account", "cuenta": "account", "name": "account", "nombre": "account",
    "type": "type", "tipo": "type",
    "currency": "currency", "moneda": "currency", "divisa": "currency",
    "institution": "institution", "entidad": "institution", "banco": "institution", "bank": "institution",
    "date": "date", "fecha": "date",
    "amount": "amount", "balance": "amount", "saldo": "amount", "importe": "amount",
    "note": "note", "nota": "note", "notes": "note", "notas": "note",
    "available_from": "available_from", "available": "available_from",
    "disponible_desde": "available_from", "disponible": "available_from",
}
REQUIRED = {"account", "date", "amount"}
# A text cell starting with one of these runs as a formula in Excel or LibreOffice (CSV injection)
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value: str) -> str:
    """Exported text that a spreadsheet shows as text: a leading ' when it would start a formula."""
    return f"'{value}" if value.startswith(FORMULA_START) else value


def unsafe_text(value: str) -> str:
    """The text as it was before safe_text, so an exported file imported back finds the same accounts."""
    return value[1:] if value.startswith("'") and value[1:].startswith(FORMULA_START) else value


def export_csv(db: Session) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    accounts = db.scalars(select(Account).order_by(Account.name))
    for account in accounts:
        for b in account.balances:
            writer.writerow([safe_text(account.name), account.type.value, account.currency,
                             safe_text(account.institution or ""), b.date.isoformat(), amount_text(b.amount),
                             safe_text(b.note or ""),
                             account.available_from.isoformat() if account.available_from else ""])
    return out.getvalue()


def parse_amount(text: str, decimal: str = ".") -> Decimal:
    """An amount written with `decimal` ("," or ".") as the decimal separator; the other one can only group
    thousands in the whole part. With ",": "1.234" is 1234.00 and "1.234,56" is 1234.56; "1,234.56" is an error.
    More than four decimals are rounded half up, as the page does."""
    group = "." if decimal == "," else ","
    value = re.sub(r"[\s\u00a0\u202f€$£]", "", text)
    whole, _, decimals = value.partition(decimal)
    if re.fullmatch(rf"[+-]?\d{{1,3}}(\{group}\d{{3}})+", whole):
        whole = whole.replace(group, "")
    sign, digits = (whole[0], whole[1:]) if whole[:1] in ("+", "-") else ("", whole)
    if not re.fullmatch(r"\d*", digits) or not re.fullmatch(r"\d*", decimals) or not (digits or decimals):
        raise ValueError(f"invalid amount '{text}' (decimal separator '{decimal}')")
    amount = Decimal(f"{sign}{digits or '0'}.{decimals or '0'}")
    amount = amount.quantize(UNIT, rounding=ROUND_HALF_UP)
    if abs(amount) > MAX_AMOUNT:
        raise ValueError(f"invalid amount '{text}' (largest {MAX_AMOUNT})")
    return amount


def parse_date(text: str) -> date:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"invalid date '{text}'")


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def detect_delimiter(header: str) -> str:
    return max((";", ",", "\t"), key=header.count)


MAX_ERRORS = 50  # error lines listed when a file is refused
# New accounts one CSV file can create: far more than anyone has, and it keeps one import short (#172)
MAX_NEW_ACCOUNTS = 1000


class TooManyAccounts(Exception):
    """The whole file is refused, not just a line."""


def import_csv(db: Session, data: bytes, default_currency: str, decimal: str = ".",
               before_change: Callable[[], None] = lambda: None, chosen: set[int] | None = None,
               preview: bool = False) -> dict:
    """Replace the balances of the accounts in the file with the file's (#221): every balance those accounts had is
    deleted; other accounts, and the accounts' milestones and contributions, are not touched. Missing accounts are
    created. All or nothing: a file with any error changes nothing (ValueError listing the lines).

    The accounts are numbered in the order they first appear in the file. `preview` changes nothing and returns
    them, with what each one has now and what the file has, so the user chooses; `chosen` (those numbers; None = all)
    imports only those, the file's rows of the others are left out. `before_change` runs once the whole file is
    checked, before anything changes (the caller's backup)."""
    text = decode(data)
    delimiter = detect_delimiter(text.split("\n", 1)[0])
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(reader, None)
    if not header:
        raise ValueError("The file is empty")
    columns = {ALIASES[h.strip().lower()]: i for i, h in reversed(list(enumerate(header))) if h.strip().lower() in ALIASES}
    missing = REQUIRED - set(columns)
    if missing:
        raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")

    # By lower-case name, so each row's lookup takes the same time however many accounts the file creates (a scan of
    # every account made a file with many new names quadratic: #172). New accounts are plain dicts until applied.
    accounts: dict[str, list] = {}
    for existing in db.scalars(select(Account)):
        accounts.setdefault(existing.name.lower(), []).append(existing)

    def institution_of(account) -> str:
        return (account.institution if isinstance(account, Account) else account["institution"]) or ""

    def find(name: str, institution: str):
        same = accounts.get(name.lower(), [])
        if institution:
            return next((a for a in same if institution_of(a).lower() == institution.lower()), None)
        if len(same) > 1:
            same = [a for a in same if not institution_of(a)]
            if not same:
                raise ValueError(f"there are several accounts named '{name}': add the institution")
        return same[0] if same else None

    # First the whole file is read and checked, without changing anything
    rows: list[tuple] = []  # (account, day, amount, note): account is an Account or a new account's dict
    seen: dict[int, set[date]] = {}  # days in the file, per account (by id(account))
    new_accounts: list[dict] = []
    errors: list[str] = []
    for line, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        cell = lambda key, row=row: row[columns[key]].strip() if key in columns and columns[key] < len(row) else ""  # noqa: E731
        try:
            name = unsafe_text(cell("account"))
            if not name or len(name) > 100:
                raise ValueError("missing or too long account name")
            day = parse_date(cell("date"))
            amount = parse_amount(cell("amount"), decimal)
            institution = unsafe_text(cell("institution"))[:100]
            account = find(name, institution)
            if account is None:
                if len(new_accounts) >= MAX_NEW_ACCOUNTS:
                    raise TooManyAccounts(f"The file creates more than {MAX_NEW_ACCOUNTS} accounts")
                kind = cell("type").lower() or "bank"
                currency = (cell("currency") or default_currency).upper()
                if kind not in AccountType.__members__:
                    raise ValueError(f"unknown type '{kind}'")
                if not re.fullmatch(r"[A-Z]{3}", currency):
                    raise ValueError(f"invalid currency '{currency}'")
                account = {"name": name, "type": AccountType(kind), "currency": currency,
                           "institution": institution or None,
                           "available_from": parse_date(cell("available_from")) if cell("available_from") else None}
                accounts.setdefault(name.lower(), []).append(account)
                new_accounts.append(account)
            days = seen.setdefault(id(account), set())
            if day in days:
                raise ValueError(f"{_label(account)}: the file has two balances on {day.isoformat()}")
            days.add(day)
            rows.append((account, day, amount, unsafe_text(cell("note"))[:300] or None))
        except ValueError as exc:
            errors.append(f"Line {line}: {exc}")
    if errors:
        more = f"\n... and {len(errors) - MAX_ERRORS} more" if len(errors) > MAX_ERRORS else ""
        raise ValueError("Nothing was imported. Fix these lines and import the file again:\n"
                         + "\n".join(errors[:MAX_ERRORS]) + more)

    in_file = accounts_in(rows)
    if preview:
        return {"accounts": [summary(db, number, account, [r for r in rows if r[0] is account])
                             for number, account in enumerate(in_file)]}
    if chosen is not None:
        if unknown := chosen - set(range(len(in_file))):
            raise ValueError(f"Unknown accounts in the file: {sorted(unknown)}")
        keep = {id(a) for number, a in enumerate(in_file) if number in chosen}
        rows = [r for r in rows if id(r[0]) in keep]
        new_accounts = [a for a in new_accounts if id(a) in keep]

    # Then it replaces, all in one commit
    before_change()
    created: dict[int, Account] = {}
    for new in new_accounts:
        created[id(new)] = Account(**new, archived=False)
        db.add(created[id(new)])
    db.flush()
    replaced = [a for a in accounts_in(rows) if isinstance(a, Account)]
    deleted = 0
    if replaced:
        deleted = db.execute(delete(Balance).where(Balance.account_id.in_([a.id for a in replaced]))).rowcount
    for account, day, amount, note in rows:
        target = account if isinstance(account, Account) else created[id(account)]
        db.add(Balance(account_id=target.id, date=day, amount=amount, note=note))
    db.commit()
    return {"accounts_created": len(new_accounts), "accounts_replaced": len(replaced),
            "balances_deleted": deleted, "balances_created": len(rows)}


def summary(db: Session, number: int, account, rows: list[tuple]) -> dict:
    """What an account has now and what the file brings, for the user to choose (#221)."""
    days = sorted(r[1] for r in rows)
    out = {"number": number, "new": not isinstance(account, Account), "balances_now": 0, "first_now": None,
           "last_now": None, "balances_in_file": len(days), "first_in_file": days[0], "last_in_file": days[-1]}
    if isinstance(account, Account):
        out |= {"name": account.name, "institution": account.institution, "account_id": account.id}
        count, first, last = db.execute(select(func.count(), func.min(Balance.date), func.max(Balance.date))
                                        .where(Balance.account_id == account.id)).one()
        out |= {"balances_now": count, "first_now": first, "last_now": last}
    else:
        out |= {"name": account["name"], "institution": account["institution"], "account_id": None}
    return out


def accounts_in(rows: list[tuple]) -> list:
    """The accounts of the rows, each once, in the file's order."""
    return list({id(row[0]): row[0] for row in rows}.values())


def _label(account) -> str:
    name, institution = (account.name, account.institution) if isinstance(account, Account) else (
        account["name"], account["institution"])
    return f"{name} ({institution})" if institution else name
