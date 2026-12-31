"""The interface preferences chosen in ⚙ (#239): language, date and number format and time zone, and whether the
accounts are boxed per institution (#243) and in how many days the money of investments can be had (#250), kept in the user's
own database (the only one, the user's encrypted one or the demo's), so they follow the user to any browser. The
browser keeps a copy so the page starts in the right language before asking."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.orm import Session

from ..deps import Context
from ..models import AppSetting

KEYS = {"lang": "pref_lang", "locale": "pref_locale", "time_zone": "pref_time_zone"}
BOXES_KEY = "pref_institution_boxes"
DAYS_KEY = "pref_investment_days"
# Investment and crypto accounts are shown as available in this many days, not now (#250); 0 = available now
DEFAULT_INVESTMENT_DAYS = 3


class Preferences(BaseModel):
    # Empty = the default: English, the format that goes with the language, the browser's time zone
    lang: str = Field("", max_length=20, pattern=r"^([a-z]{2,3}(-[A-Za-z0-9]{1,8})*)?$")
    locale: str = Field("", max_length=35, pattern=r"^([A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*)?$")
    time_zone: str = Field("", max_length=64, pattern=r"^[A-Za-z0-9_+\-/]*$")
    # "Group by institution" above the accounts list (#243); left out = unchanged
    institution_boxes: StrictBool | None = None
    # Days to get the money of investment and crypto accounts (#250); left out = unchanged
    investment_days: int | None = Field(None, ge=0, le=30, strict=True)


class StoredPreferences(Preferences):
    saved: bool  # false until the user's first browser stores its own
    # null until stored (preferences saved before #243 have none): the browser keeps its own and stores it
    institution_boxes: StrictBool | None = None
    investment_days: int = DEFAULT_INVESTMENT_DAYS


def stored(db: Session, data: dict) -> dict:
    boxes, days = db.get(AppSetting, BOXES_KEY), db.get(AppSetting, DAYS_KEY)
    return {**data, "institution_boxes": None if boxes is None else boxes.value == "1",
            "investment_days": int(days.value) if days is not None else DEFAULT_INVESTMENT_DAYS}


def store(db: Session, key: str, value: str) -> None:
    setting = db.get(AppSetting, key)
    if setting is None:
        db.add(AppSetting(key=key, value=value))
    else:
        setting.value = value


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    get_db = ctx.get_db

    @router.get("/api/preferences", response_model=StoredPreferences)
    def preferences(db: Session = Depends(get_db)):
        saved = {field: db.get(AppSetting, key) for field, key in KEYS.items()}
        return stored(db, {"saved": any(saved.values()), **{field: s.value if s else "" for field, s in saved.items()}})

    @router.put("/api/preferences", response_model=StoredPreferences)
    def save_preferences(data: Preferences, db: Session = Depends(get_db)):
        for field, key in KEYS.items():
            store(db, key, getattr(data, field))
        if data.institution_boxes is not None:
            store(db, BOXES_KEY, "1" if data.institution_boxes else "0")
        if data.investment_days is not None:
            store(db, DAYS_KEY, str(data.investment_days))
        db.commit()
        return stored(db, {"saved": True, **data.model_dump(exclude={"institution_boxes", "investment_days"})})

    return router
