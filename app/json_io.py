"""Export and import of all the data as JSON: every account with all its fields, balances, milestones and
contributions, recurring contributions, and the loans (mortgages and others) with their prepayments.

Format (FORMAT_VERSION 5; versions 1 to 4 files are still read):

    {"format": "accounts-balance-tracker", "version": 5, "exported_at": "...", "app_version": "...",
     "accounts": [{"name": "...", "type": "bank", "currency": "EUR", "institution": null,
                   "available_from": null, "notes": null, "archived": false,
                   "balances": [{"date": "2026-01-31", "amount": "1234.56", "note": null}],
                   "milestones": [{"date": "2026-02-01", "amount": "300.00", "description": "..."}],
                   "contributions": [{"date": "2026-01-05", "amount": "500.00", "note": null}],
                   "recurring": [{"amount": "100.00", "frequency": "monthly", "day": 5, "start": "2026-01-01",
                                  "end": null, "note": null}]}],
     "mortgages": [{"name": "...", "kind": "mortgage", "institution": null, "currency": "EUR", "principal": "150000.00",
                    "rate": "2.95", "discount": "0.5", "apr": null, "term_months": 300,
                    "account": {"name": "...", "institution": null}, "first_payment": "2024-02-05",
                    "payment_day": 5, "notes": null,
                    "prepayments": [{"date": "2025-06-10", "amount": "6000.00", "mode": "reduce_term",
                                     "fee": "0.00", "note": null}]}]}

`contributions` came later (0.39.0), `mortgages` with version 3 (0.42.0), `recurring` with version 4 (#208) and the
loans' `kind`, `apr` and `account` (the account they are charged to, one of the file's accounts, or null) with version 5
(#232); a file without them imports as before (a loan without `kind` is a mortgage). `contributions` has only the ones added by hand: the ones a recurring contribution
made are made again from it when the file is imported (up to that day).

Amounts are text, so they keep their exact decimals: up to 4 since version 2 (#120; version 1 had 2). Two ways to import:
- replace: the database ends up with exactly the file's data (the caller makes a backup first).
- merge: only what is not there yet is added. An account is found by its name and institution (as in the
  CSV import); a balance that already exists for that account and date, or the same milestone (account,
  date, amount and description), or the same contribution (account, date, amount and note), or the same recurring
  contribution (account and all its fields), is not imported and is listed as a duplicate. An existing account keeps
  its own fields.
The whole file is checked before anything is changed: a file with an error changes nothing.
"""
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import islice
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from . import clock
from .models import (
    INVESTMENT_TYPES,
    Account,
    AccountType,
    Balance,
    Contribution,
    ContributionSchedule,
    Frequency,
    LoanKind,
    Milestone,
    Mortgage,
    Prepayment,
    PrepaymentMode,
)
from .recurring import MAX_OCCURRENCES, occurrences, sync
from .schemas import Currency, DecimalAmount, Name, Note, Notes, Rate, amount_text

FORMAT = "accounts-balance-tracker"
FORMAT_VERSION = 5
MAX_LISTED = 200  # duplicates listed in the answer; the count is always the full one


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")

    @field_validator("institution", "note", "notes", mode="before", check_fields=False)
    @classmethod
    def empty_is_none(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class BalanceIn(_Item):
    date: date
    amount: DecimalAmount
    note: Note | None = None


class MilestoneIn(_Item):
    date: date
    amount: DecimalAmount
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ContributionIn(_Item):
    date: date
    amount: DecimalAmount
    note: Note | None = None


class RecurringIn(_Item):
    amount: DecimalAmount = Field(gt=0)
    frequency: Frequency
    day: int = Field(ge=1, le=31)
    start: date
    end: date | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.frequency == Frequency.weekly and self.day > 7:
            raise ValueError("a weekly contribution's day is a day of the week: 1 (Monday) to 7 (Sunday)")
        if self.end is not None and self.end < self.start:
            raise ValueError("the end can't be before the start")
        return self

    def key(self) -> tuple:
        return self.amount, self.frequency, self.day, self.start, self.end, self.note


class AccountIn(_Item):
    name: Name
    type: AccountType = AccountType.bank
    currency: Currency = "EUR"
    institution: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    available_from: date | None = None
    notes: Notes | None = None
    archived: bool = False
    balances: list[BalanceIn] = []
    milestones: list[MilestoneIn] = []
    contributions: list[ContributionIn] = []
    recurring: list[RecurringIn] = []


class PrepaymentIn(_Item):
    date: date
    amount: DecimalAmount = Field(gt=0)
    mode: PrepaymentMode
    fee: DecimalAmount = Field(Decimal(0), ge=0)
    note: Note | None = None


class AccountRef(_Item):
    """An account named by its name and institution, as in the file's `accounts`."""
    name: Name
    institution: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None


class MortgageIn(_Item):
    name: Name
    kind: LoanKind = LoanKind.mortgage
    institution: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    account: AccountRef | None = None
    currency: Currency = "EUR"
    principal: DecimalAmount = Field(gt=0)
    rate: Rate
    discount: Rate = Decimal(0)
    apr: Rate | None = None
    term_months: int = Field(ge=1, le=600)
    first_payment: date
    payment_day: int = Field(ge=1, le=31)
    notes: Notes | None = None
    prepayments: list[PrepaymentIn] = []

    @field_validator("discount")
    @classmethod
    def discount_below_rate(cls, value: Decimal, info) -> Decimal:
        if info.data.get("rate") is not None and value > info.data["rate"]:
            raise ValueError("the discount can't be more than the rate")
        return value


class Backup(_Item):
    format: str
    version: int
    accounts: list[AccountIn]
    mortgages: list[MortgageIn] = []


def _text(value: Decimal) -> str:
    return amount_text(value)


def _rate(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def export_json(db: Session, app_version: str = "") -> str:
    accounts = db.scalars(select(Account).order_by(Account.name, Account.institution, Account.id)
                          .options(selectinload(Account.balances), selectinload(Account.milestones),
                                   selectinload(Account.contributions), selectinload(Account.schedules)))
    mortgages = db.scalars(select(Mortgage).order_by(Mortgage.name, Mortgage.institution, Mortgage.id)
                           .options(selectinload(Mortgage.prepayments)))
    names = {a.id: {"name": a.name, "institution": a.institution} for a in db.execute(
        select(Account.id, Account.name, Account.institution))}
    data = {
        "format": FORMAT, "version": FORMAT_VERSION,
        "exported_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "app_version": app_version,
        "accounts": [{
            "name": a.name, "type": a.type.value, "currency": a.currency, "institution": a.institution,
            "available_from": a.available_from.isoformat() if a.available_from else None,
            "notes": a.notes, "archived": a.archived,
            "balances": [{"date": b.date.isoformat(), "amount": _text(b.amount), "note": b.note} for b in a.balances],
            "milestones": [{"date": m.date.isoformat(), "amount": _text(m.amount), "description": m.description}
                           for m in a.milestones],
            "contributions": [{"date": c.date.isoformat(), "amount": _text(c.amount), "note": c.note}
                              for c in a.contributions if c.schedule_id is None],
            "recurring": [{"amount": _text(r.amount), "frequency": r.frequency.value, "day": r.day,
                           "start": r.start.isoformat(), "end": r.end.isoformat() if r.end else None, "note": r.note}
                          for r in a.schedules],
        } for a in accounts],
        "mortgages": [{
            "name": m.name, "kind": m.kind.value, "institution": m.institution, "currency": m.currency,
            "principal": _text(m.principal), "rate": _rate(m.rate), "discount": _rate(m.discount),
            "apr": _rate(m.apr) if m.apr is not None else None, "term_months": m.term_months,
            "account": names.get(m.account_id),
            "first_payment": m.first_payment.isoformat(), "payment_day": m.payment_day, "notes": m.notes,
            "prepayments": [{"date": p.date.isoformat(), "amount": _text(p.amount), "mode": p.mode.value,
                             "fee": _text(p.fee), "note": p.note} for p in m.prepayments],
        } for m in mortgages],
    }
    return json.dumps(data, ensure_ascii=False, indent=1)


def _key(name: str, institution: str | None) -> tuple[str, str]:
    return name.lower(), (institution or "").lower()


def _label(name: str, institution: str | None) -> str:
    return f"{name} ({institution})" if institution else name


def parse_backup(data: bytes) -> Backup:
    """The file checked as a whole; ValueError with the reason if it is not a valid export."""
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("The file is not JSON") from None
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise ValueError("The file is not an export of this app")
    if not isinstance(raw.get("version"), int) or raw["version"] > FORMAT_VERSION:
        raise ValueError(f"The file is from a newer version of the app (format {raw.get('version')}); update the app")
    try:
        backup = Backup.model_validate(raw)
    except ValidationError as exc:
        error = exc.errors()[0]
        where = ".".join(str(part) for part in error["loc"])
        raise ValueError(f"Invalid file: {where}: {error['msg']}") from None
    seen = set()
    for account in backup.accounts:
        key = _key(account.name, account.institution)
        if key in seen:
            raise ValueError(f"Invalid file: the account '{_label(account.name, account.institution)}' is there twice")
        seen.add(key)
        days = [b.date for b in account.balances]
        if len(days) != len(set(days)):
            raise ValueError(f"Invalid file: '{_label(account.name, account.institution)}' has two balances on the same day")
        if account.recurring and account.type not in INVESTMENT_TYPES:
            raise ValueError(f"Invalid file: '{_label(account.name, account.institution)}' has recurring contributions "
                             "but isn't an investment, pension or crypto account")
        for r in account.recurring:
            days = occurrences(r.frequency, r.day, r.start, r.end, clock.today())
            if next(islice(days, MAX_OCCURRENCES, None), None) is not None:
                raise ValueError(f"Invalid file: a recurring contribution of '{_label(account.name, account.institution)}'"
                                 f" makes more than {MAX_OCCURRENCES} contributions")
    accounts = {_key(a.name, a.institution) for a in backup.accounts}
    seen = set()
    for mortgage in backup.mortgages:
        key = _key(mortgage.name, mortgage.institution)
        if key in seen:
            raise ValueError(f"Invalid file: the loan '{_label(mortgage.name, mortgage.institution)}' is there twice")
        seen.add(key)
        ref = mortgage.account
        if ref is not None and _key(ref.name, ref.institution) not in accounts:
            raise ValueError(f"Invalid file: the loan '{_label(mortgage.name, mortgage.institution)}' is charged to "
                             f"'{_label(ref.name, ref.institution)}', which isn't among the file's accounts")
    return backup


def _new_account(account: AccountIn) -> Account:
    return Account(name=account.name, type=account.type, currency=account.currency, institution=account.institution,
                   available_from=account.available_from, notes=account.notes, archived=account.archived)


def import_json(db: Session, backup: Backup, replace: bool) -> dict:
    result = {"accounts_created": 0, "balances_created": 0, "milestones_created": 0, "contributions_created": 0,
              "recurring_created": 0,
              "mortgages_created": 0, "prepayments_created": 0, "duplicates_count": 0, "duplicates": []}

    def duplicate(text: str) -> None:
        result["duplicates_count"] += 1
        if len(result["duplicates"]) < MAX_LISTED:
            result["duplicates"].append(text)

    if replace:
        # Balances and milestones go with their account (ON DELETE CASCADE); deleted explicitly too, in case
        db.execute(delete(Balance))
        db.execute(delete(Milestone))
        db.execute(delete(Contribution))
        db.execute(delete(ContributionSchedule))
        db.execute(delete(Account))
        db.execute(delete(Prepayment))
        db.execute(delete(Mortgage))
        db.flush()
        existing: dict[tuple[str, str], Account] = {}
        existing_mortgages: dict[tuple[str, str], Mortgage] = {}
    else:
        existing = {_key(a.name, a.institution): a for a in db.scalars(select(Account))}
        existing_mortgages = {_key(m.name, m.institution): m for m in db.scalars(select(Mortgage))}

    account_ids: dict[tuple[str, str], int] = {}  # the file's accounts, in the database now
    for item in backup.accounts:
        label = _label(item.name, item.institution)
        account = existing.get(_key(item.name, item.institution))
        if account is None:
            account = _new_account(item)
            db.add(account)
            db.flush()
            result["accounts_created"] += 1
            days, milestones, contributions, recurring = set(), set(), set(), set()
        else:
            days = set(db.scalars(select(Balance.date).where(Balance.account_id == account.id)))
            milestones = {(m.date, m.amount, m.description)
                          for m in db.scalars(select(Milestone).where(Milestone.account_id == account.id))}
            contributions = {(c.date, c.amount, c.note)
                             for c in db.scalars(select(Contribution).where(Contribution.account_id == account.id,
                                                                             Contribution.schedule_id.is_(None)))}
            recurring = {(r.amount, r.frequency, r.day, r.start, r.end, r.note) for r in account.schedules}
            if item.recurring and account.type not in INVESTMENT_TYPES:
                raise ValueError(f"'{label}' already exists and isn't an investment, pension or crypto account: it "
                                 "can't have the file's recurring contributions")
        account_ids[_key(item.name, item.institution)] = account.id
        for b in item.balances:
            if b.date in days:
                duplicate(f"{label}: balance on {b.date.isoformat()}")
                continue
            db.add(Balance(account_id=account.id, date=b.date, amount=b.amount, note=b.note))
            days.add(b.date)
            result["balances_created"] += 1
        for m in item.milestones:
            key = (m.date, m.amount, m.description)
            if key in milestones:
                duplicate(f"{label}: milestone '{m.description}' on {m.date.isoformat()}")
                continue
            db.add(Milestone(account_id=account.id, date=m.date, amount=m.amount, description=m.description))
            milestones.add(key)
            result["milestones_created"] += 1
        for c in item.contributions:
            key = (c.date, c.amount, c.note)
            if key in contributions:
                duplicate(f"{label}: contribution on {c.date.isoformat()}")
                continue
            db.add(Contribution(account_id=account.id, date=c.date, amount=c.amount, note=c.note))
            contributions.add(key)
            result["contributions_created"] += 1
        for r in item.recurring:
            if r.key() in recurring:
                duplicate(f"{label}: recurring contribution from {r.start.isoformat()}")
                continue
            schedule = ContributionSchedule(account_id=account.id, **r.model_dump())
            db.add(schedule)
            sync(db, schedule)  # its contributions up to today
            recurring.add(r.key())
            result["recurring_created"] += 1

    for item in backup.mortgages:
        label = _label(item.name, item.institution)
        mortgage = existing_mortgages.get(_key(item.name, item.institution))
        if mortgage is None:
            fields = item.model_dump(exclude={"prepayments", "account"})
            ref = item.account
            mortgage = Mortgage(**fields, account_id=ref and account_ids[_key(ref.name, ref.institution)])
            db.add(mortgage)
            db.flush()
            result["mortgages_created"] += 1
            prepayments = set()
        else:
            prepayments = {(p.date, p.amount, p.mode)
                           for p in db.scalars(select(Prepayment).where(Prepayment.mortgage_id == mortgage.id))}
        for p in item.prepayments:
            key = (p.date, p.amount, p.mode)
            if key in prepayments:
                duplicate(f"{label}: prepayment on {p.date.isoformat()}")
                continue
            db.add(Prepayment(mortgage_id=mortgage.id, date=p.date, amount=p.amount, mode=p.mode, fee=p.fee,
                              note=p.note))
            prepayments.add(key)
            result["prepayments_created"] += 1
    db.commit()
    return result
