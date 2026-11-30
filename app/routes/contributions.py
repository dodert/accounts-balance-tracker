"""Contributions: money put into (or taken out of) an account, drawn on its chart next to its balance; and the
recurring contributions (#208) that make them on their own (app/recurring.py)."""
from itertools import islice

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..deps import Context, get_account_or_404, get_contribution_or_404
from ..models import INVESTMENT_TYPES, Contribution, ContributionSchedule
from ..recurring import MAX_OCCURRENCES, materialize_due, occurrences, sync
from ..schemas import ContributionIn, ContributionOut, RecurringIn, RecurringOut

AUTOMATIC = "Made by a recurring contribution: change the recurring contribution instead"


def get_schedule_or_404(db: Session, schedule_id: int) -> ContributionSchedule:
    schedule = db.get(ContributionSchedule, schedule_id)
    if not schedule:
        raise HTTPException(404, "Recurring contribution not found")
    return schedule


def manual_contribution_or_error(db: Session, contribution_id: int) -> Contribution:
    contribution = get_contribution_or_404(db, contribution_id)
    if contribution.schedule_id is not None:
        raise HTTPException(409, AUTOMATIC)
    return contribution


def apply_schedule(db: Session, schedule: ContributionSchedule, data: RecurringIn) -> None:
    """Set the schedule's fields and regenerate its contributions (all of them: past ones too), or refuse a schedule
    that would make too many at once."""
    days = occurrences(data.frequency, data.day, data.start, data.end, clock.today())
    if next(islice(days, MAX_OCCURRENCES, None), None) is not None:
        raise HTTPException(422, f"That makes more than {MAX_OCCURRENCES} contributions up to today: check the start")
    for key, value in data.model_dump().items():
        setattr(schedule, key, value)
    sync(db, schedule)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    get_db = ctx.get_db

    @router.get("/api/contributions", response_model=list[ContributionOut])
    def list_contributions(account_id: int | None = None, db: Session = Depends(get_db)):
        materialize_due(db)
        stmt = select(Contribution).order_by(Contribution.date, Contribution.id)
        if account_id is not None:
            stmt = stmt.where(Contribution.account_id == account_id)
        return db.scalars(stmt).all()

    @router.post("/api/accounts/{account_id}/contributions", response_model=ContributionOut, status_code=201)
    def add_contribution(account_id: int, data: ContributionIn, db: Session = Depends(get_db)):
        get_account_or_404(db, account_id)
        contribution = Contribution(account_id=account_id, **data.model_dump())
        db.add(contribution)
        db.commit()
        db.refresh(contribution)
        return contribution

    @router.put("/api/contributions/{contribution_id}", response_model=ContributionOut)
    def update_contribution(contribution_id: int, data: ContributionIn, db: Session = Depends(get_db)):
        contribution = manual_contribution_or_error(db, contribution_id)
        for key, value in data.model_dump().items():
            setattr(contribution, key, value)
        db.commit()
        db.refresh(contribution)
        return contribution

    @router.delete("/api/contributions/{contribution_id}", status_code=204)
    def delete_contribution(contribution_id: int, db: Session = Depends(get_db)):
        db.delete(manual_contribution_or_error(db, contribution_id))
        db.commit()

    # --- Recurring contributions (#208) ---

    @router.get("/api/schedules", response_model=list[RecurringOut])
    def list_schedules(account_id: int | None = None, db: Session = Depends(get_db)):
        stmt = select(ContributionSchedule).order_by(ContributionSchedule.id)
        if account_id is not None:
            stmt = stmt.where(ContributionSchedule.account_id == account_id)
        return db.scalars(stmt).all()

    @router.post("/api/accounts/{account_id}/schedules", response_model=RecurringOut, status_code=201)
    def add_schedule(account_id: int, data: RecurringIn, db: Session = Depends(get_db)):
        account = get_account_or_404(db, account_id)
        if account.type not in INVESTMENT_TYPES:
            raise HTTPException(422, "Only investment, pension and crypto accounts have recurring contributions")
        schedule = ContributionSchedule(account_id=account_id)
        db.add(schedule)
        apply_schedule(db, schedule, data)
        db.commit()
        return schedule

    @router.put("/api/schedules/{schedule_id}", response_model=RecurringOut)
    def update_schedule(schedule_id: int, data: RecurringIn, db: Session = Depends(get_db)):
        schedule = get_schedule_or_404(db, schedule_id)
        apply_schedule(db, schedule, data)
        db.commit()
        return schedule

    @router.delete("/api/schedules/{schedule_id}", status_code=204)
    def delete_schedule(schedule_id: int, db: Session = Depends(get_db)):
        db.delete(get_schedule_or_404(db, schedule_id))  # with every contribution it made
        db.commit()

    return router
