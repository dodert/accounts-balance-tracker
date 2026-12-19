"""The interface preferences chosen in ⚙ (#239): language, date and number format and time zone, and whether the
accounts are boxed per institution (#243), kept in the user's
own database (the only one, the user's encrypted one or the demo's), so they follow the user to any browser. The
browser keeps a copy so the page starts in the right language before asking."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.orm import Session

from ..deps import Context
from ..models import AppSetting

KEYS = {"lang": "pref_lang", "locale": "pref_locale", "time_zone": "pref_time_zone"}
BOXES_KEY = "pref_institution_boxes"


class Preferences(BaseModel):
    # Empty = the default: English, the format that goes with the language, the browser's time zone
    lang: str = Field("", max_length=20, pattern=r"^([a-z]{2,3}(-[A-Za-z0-9]{1,8})*)?$")
    locale: str = Field("", max_length=35, pattern=r"^([A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*)?$")
    time_zone: str = Field("", max_length=64, pattern=r"^[A-Za-z0-9_+\-/]*$")
    # "Group by institution" above the accounts list (#243); left out = unchanged
    institution_boxes: StrictBool | None = None


class StoredPreferences(Preferences):
    saved: bool  # false until the user's first browser stores its own
    # null until stored (preferences saved before #243 have none): the browser keeps its own and stores it
    institution_boxes: StrictBool | None = None


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    get_db = ctx.get_db

    @router.get("/api/preferences", response_model=StoredPreferences)
    def preferences(db: Session = Depends(get_db)):
        stored = {field: db.get(AppSetting, key) for field, key in KEYS.items()}
        boxes = db.get(AppSetting, BOXES_KEY)
        return {"saved": any(stored.values()), **{field: s.value if s else "" for field, s in stored.items()},
                "institution_boxes": None if boxes is None else boxes.value == "1"}

    @router.put("/api/preferences", response_model=StoredPreferences)
    def save_preferences(data: Preferences, db: Session = Depends(get_db)):
        for field, key in KEYS.items():
            value = getattr(data, field)
            setting = db.get(AppSetting, key)
            if setting is None:
                db.add(AppSetting(key=key, value=value))
            else:
                setting.value = value
        if data.institution_boxes is not None:
            value = "1" if data.institution_boxes else "0"
            setting = db.get(AppSetting, BOXES_KEY)
            if setting is None:
                db.add(AppSetting(key=BOXES_KEY, value=value))
            else:
                setting.value = value
        db.commit()
        boxes = db.get(AppSetting, BOXES_KEY)
        return {"saved": True, **data.model_dump(), "institution_boxes": None if boxes is None else boxes.value == "1"}

    return router
