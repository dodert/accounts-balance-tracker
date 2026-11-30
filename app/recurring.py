"""Recurring contributions (#208): the days a schedule makes a contribution, and keeping its contributions in step.

Nothing runs in the background (in multi-user a user's database can only be opened during their own requests), so
the contributions due are created when the data is read: `materialize_due` runs before the accounts and the
contributions are listed or exported, up to the user's today (clock.today()). Saving a schedule regenerates all of
its contributions (`sync`): changes apply to the past ones too.
"""
import calendar
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import clock
from .models import Contribution, ContributionSchedule, Frequency

MONTHS = {Frequency.monthly: 1, Frequency.quarterly: 3, Frequency.yearly: 12}
# The most contributions one schedule may have made when it is saved: a typo in the start year can't add thousands
MAX_OCCURRENCES = 3000


def occurrences(frequency: Frequency, day: int, start: date, end: date | None, until: date):
    """The days a schedule makes a contribution, from `start` to `end` and `until` (all included), oldest first.
    Weekly: every `day` of the week (1 = Monday). Otherwise every 1, 3 or 12 months counted from the start's month,
    on day `day` of the month or the month's last day when it is shorter; a period whose day is before the start is
    skipped (start on 20 February, day 5, quarterly: 5 May first). A day of the month that falls on a Saturday or
    Sunday moves to the next Monday, as a bank does (the start and end apply to the day before it moved)."""
    last = min(end, until) if end else until
    if frequency == Frequency.weekly:
        current = start + timedelta(days=(day - 1 - start.weekday()) % 7)
        while current <= last:
            yield current
            current += timedelta(days=7)
        return
    step, k = MONTHS[frequency], 0
    while True:
        months = start.year * 12 + start.month - 1 + k * step
        year, month = divmod(months, 12)
        month += 1
        current = date(year, month, min(day, calendar.monthrange(year, month)[1]))
        if current > last:
            return
        if current >= start:
            current = next_weekday(current)
            if current > until:  # moved past today: not due yet
                return
            yield current
        k += 1


def next_weekday(day: date) -> date:
    """The day itself from Monday to Friday; a Saturday or Sunday moves to the next Monday."""
    return day + timedelta(days=7 - day.weekday()) if day.weekday() >= 5 else day


def due(schedule: ContributionSchedule, until: date) -> list[date]:
    return list(occurrences(schedule.frequency, schedule.day, schedule.start, schedule.end, until))


def sync(db: Session, schedule: ContributionSchedule, until: date | None = None) -> None:
    """Make the schedule's contributions exactly the ones due up to `until` (the user's today), with its amount and
    note: missing ones are added, the ones no longer due removed, the rest changed. Not committed."""
    wanted = set(due(schedule, until or clock.today()))
    for contribution in list(schedule.contributions):
        if contribution.date in wanted:
            wanted.discard(contribution.date)
            contribution.amount, contribution.note = schedule.amount, schedule.note
            contribution.account_id = schedule.account_id
        else:
            schedule.contributions.remove(contribution)
    for day in sorted(wanted):
        schedule.contributions.append(Contribution(account_id=schedule.account_id, date=day, amount=schedule.amount,
                                                   note=schedule.note))


def materialize_due(db: Session) -> int:
    """Create the contributions every schedule should have made by the user's today and hasn't yet (the ones of the
    days that passed since the data was last read), in one commit. Returns how many were created."""
    schedules = db.scalars(select(ContributionSchedule)).all()
    if not schedules:
        return 0
    made: dict[int, set[date]] = {}
    for schedule_id, day in db.execute(select(Contribution.schedule_id, Contribution.date)
                                       .where(Contribution.schedule_id.is_not(None))):
        made.setdefault(schedule_id, set()).add(day)
    today, created = clock.today(), 0
    for schedule in schedules:
        have = made.get(schedule.id, set())
        for day in due(schedule, today):
            if day not in have:
                db.add(Contribution(account_id=schedule.account_id, schedule_id=schedule.id, date=day,
                                    amount=schedule.amount, note=schedule.note))
                created += 1
    if created:
        try:
            db.commit()
        except IntegrityError:  # another request (single-user: they don't wait for each other) just made them
            db.rollback()
            return 0
    return created
