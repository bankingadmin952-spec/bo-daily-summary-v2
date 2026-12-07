import calendar
import os
import re
from pathlib import Path
from urllib.parse import quote
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, date, timezone
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import extract
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from passlib.context import CryptContext
from jose import jwt, JWTError

from database import Base, engine, get_db, SessionLocal
from models import (
    User,
    TempDailyBORecord,
    TempStampStockRecord,
    DailyBORecord,
    StampStockRecord,
    MonthlyBOReport,
)
from excel_email import (
    build_excel_workbook,
    build_monthly_excel_workbook,
    dispatch_monthly_emails,
)
from scheduler import (
    start_scheduler,
    scheduler,
    promote_temp_to_permanent,
    generate_monthly_reports_up_to_yesterday,
)

Base.metadata.create_all(bind=engine)


def build_content_disposition(raw_name: str, suffix: str) -> str:
    """Builds an ASCII + UTF-8 RFC 5987 Content-Disposition header safe for Tamil/Unicode names."""
    ascii_base = re.sub(r"[^A-Za-z0-9_-]", "_", raw_name).strip("_") or "BO_Report"
    ascii_filename = f"{ascii_base}_{suffix}.xlsx"
    utf8_filename = quote(f"{raw_name.replace(' ', '_')}_{suffix}.xlsx")
    return f"attachment; filename=\"{ascii_filename}\"; filename*=UTF-8''{utf8_filename}"


def send_all_monthly_excel_emails(target_year: int | None = None, target_month: int | None = None):
    """Generates and emails the 31-day consolidated monthly .xlsx register on the last day of the month."""
    now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
    year = target_year or now_ist.year
    month = target_month or now_ist.month

    db = SessionLocal()
    try:
        users = db.query(User).filter(User.role == "USER").all()
        for u in users:
            records = (
                db.query(DailyBORecord)
                .filter(
                    DailyBORecord.user_id == u.id,
                    extract("year", DailyBORecord.statement_date) == year,
                    extract("month", DailyBORecord.statement_date) == month,
                )
                .all()
            )
            stamps = (
                db.query(StampStockRecord)
                .filter(
                    StampStockRecord.user_id == u.id,
                    extract("year", StampStockRecord.stock_date) == year,
                    extract("month", StampStockRecord.stock_date) == month,
                )
                .all()
            )
            records_by_day = {r.statement_date.day: r for r in records}
            stamps_by_day = {s.stock_date.day: s for s in stamps}

            user_dict = {
                "full_name": u.full_name,
                "bo_name": u.bo_name,
                "bo_code": u.bo_code,
                "email": u.email,
            }
            dispatch_monthly_emails(user_dict, year, month, records_by_day, stamps_by_day)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Only run persistent APScheduler locally; Vercel uses HTTP Cron triggers
    if not os.getenv("VERCEL"):
        start_scheduler()
        if not scheduler.get_job("monthly_excel_email_dispatch"):
            scheduler.add_job(
                send_all_monthly_excel_emails,
                "cron",
                id="monthly_excel_email_dispatch",
                day="last",
                hour=20,
                minute=30,
                timezone=ZoneInfo("Asia/Kolkata"),
            )
        generate_monthly_reports_up_to_yesterday()
    yield
    if not os.getenv("VERCEL") and scheduler.running:
        scheduler.shutdown()


app = FastAPI(title="Daily BO Summary v2.0", lifespan=lifespan)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

SECRET_KEY = os.getenv("JWT_SECRET_KEY", "secret_key_2026")
ALGORITHM = "HS256"

# Resolve frontend directory (bo_daily_summary_v2/frontend)
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

PHONE_REGEX = r"^(\+91[\-\s]?)?[6-9][0-9]{9}$|^0[0-9]{2,4}[\-\s]?[0-9]{6,8}$"


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    bo_name: str = Field(..., min_length=3, max_length=120)
    bo_code: str = Field(..., min_length=3, max_length=50, pattern=r"^[A-Za-z0-9\-_]+$")
    email: EmailStr
    phone: str = Field(..., pattern=PHONE_REGEX)
    password: str = Field(..., min_length=6, max_length=128)
    initial_ob: float = Field(default=0.0, ge=0.0)
    role: str = "USER"
    invite_code: str = ""

    @field_validator("full_name", "bo_name", "bo_code")
    @classmethod
    def strip_and_check_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank or whitespace only")
        return cleaned


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1)
    role: str


class ProfileUpdateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    bo_name: str = Field(..., min_length=3, max_length=120)
    bo_code: str = Field(..., min_length=3, max_length=50, pattern=r"^[A-Za-z0-9\-_]+$")
    phone: str = Field(..., pattern=PHONE_REGEX)
    initial_ob: float = Field(..., ge=0.0)

    @field_validator("full_name", "bo_name", "bo_code")
    @classmethod
    def strip_and_check_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank or whitespace only")
        return cleaned


class DailyRecordRequest(BaseModel):
    statement_date: date
    opening_balance: float
    receipts_json: dict
    payments_json: dict
    total_receipts: float
    total_payments: float
    calculated_cb: float
    actual_cash: float
    boda_balance: float = 0.0
    excess_shortage: float
    tally_status: str
    remarks: str = ""


class StampRecordRequest(BaseModel):
    stock_date: date
    revenue_items_json: list
    postage_items_json: list
    revenue_total_cost: float
    postage_total_cost: float
    grand_stamp_cost: float


def create_token(user: User):
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(creds: HTTPAuthorizationCredentials = Depends(security), db: Session = Depends(get_db)) -> User:
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub"))
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def get_admin_user(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return current_user


def verify_cron_auth(authorization: str | None):
    cron_secret = os.getenv("CRON_SECRET")
    if cron_secret and authorization != f"Bearer {cron_secret}":
        raise HTTPException(status_code=401, detail="Unauthorized cron trigger")


# ==============================================================================
# VERCEL CRON ENDPOINTS
# ==============================================================================
@app.get("/api/cron/daily-6pm")
def cron_daily_6pm(authorization: str | None = Header(default=None)):
    """Triggered daily at 6:00 PM IST (12:30 UTC) via Vercel Cron."""
    verify_cron_auth(authorization)
    promote_temp_to_permanent()
    generate_monthly_reports_up_to_yesterday()
    return {"status": "6 PM promotion and monthly rollup completed"}


@app.get("/api/cron/monthly-email")
def cron_monthly_email(authorization: str | None = Header(default=None)):
    """Triggered on the last day of the month to email consolidated 31-day Excel registers."""
    verify_cron_auth(authorization)
    send_all_monthly_excel_emails()
    return {"status": "Monthly Excel emails dispatched"}


# ==============================================================================
# AUTH & PROFILE ENDPOINTS
# ==============================================================================
@app.post("/api/auth/register")
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    if req.role == "ADMIN" and req.invite_code != os.getenv("ADMIN_INVITE_CODE", "POST2026"):
        raise HTTPException(status_code=403, detail="Invalid Admin Invite Code")
    if db.query(User).filter((User.email == str(req.email)) | (User.bo_code == req.bo_code)).first():
        raise HTTPException(status_code=400, detail="Email or BO Code already registered")

    user = User(
        full_name=req.full_name,
        bo_name=req.bo_name,
        bo_code=req.bo_code,
        email=str(req.email),
        phone=req.phone,
        password_hash=pwd_context.hash(req.password),
        role=req.role,
        initial_ob=req.initial_ob,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"token": create_token(user), "role": user.role}


@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == str(req.email), User.role == req.role).first()
    if not user or not pwd_context.verify(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials or wrong login portal")
    return {"token": create_token(user), "role": user.role}


@app.get("/api/profile")
def get_profile(user: User = Depends(get_current_user)):
    return {
        "id": user.id,
        "full_name": user.full_name,
        "bo_name": user.bo_name,
        "bo_code": user.bo_code,
        "email": user.email,
        "phone": user.phone,
        "role": user.role,
        "initial_ob": user.initial_ob,
    }


@app.put("/api/profile")
def update_profile(req: ProfileUpdateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    duplicate_code = db.query(User).filter(User.bo_code == req.bo_code, User.id != user.id).first()
    if duplicate_code:
        raise HTTPException(status_code=400, detail="BO Code already assigned to another account")

    user.full_name = req.full_name
    user.bo_name = req.bo_name
    user.bo_code = req.bo_code
    user.phone = req.phone
    user.initial_ob = req.initial_ob
    db.commit()
    return {"message": "Profile updated successfully"}


# ==============================================================================
# DAILY BO & STAMP STOCK ENDPOINTS
# ==============================================================================
@app.get("/api/records/init-today")
def init_today(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    temp_rec = db.query(TempDailyBORecord).filter(
        TempDailyBORecord.user_id == user.id,
        TempDailyBORecord.statement_date == date.today(),
    ).first()

    temp_stamp = db.query(TempStampStockRecord).filter(
        TempStampStockRecord.user_id == user.id,
        TempStampStockRecord.stock_date == date.today(),
    ).first()

    last_perm_record = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id)
        .order_by(DailyBORecord.statement_date.desc(), DailyBORecord.id.desc())
        .first()
    )
    opening_balance = last_perm_record.calculated_cb if last_perm_record else user.initial_ob

    last_perm_stamp = (
        db.query(StampStockRecord)
        .filter(StampStockRecord.user_id == user.id)
        .order_by(StampStockRecord.stock_date.desc(), StampStockRecord.id.desc())
        .first()
    )

    return {
        "today": str(date.today()),
        "opening_balance": temp_rec.opening_balance if temp_rec else opening_balance,
        "temp_draft": {
            "receipts_json": temp_rec.receipts_json,
            "payments_json": temp_rec.payments_json,
            "actual_cash": temp_rec.actual_cash,
            "boda_balance": temp_rec.boda_balance,
            "remarks": temp_rec.remarks,
        }
        if temp_rec
        else None,
        "last_stamp": {
            "revenue": temp_stamp.revenue_items_json
            if temp_stamp
            else (last_perm_stamp.revenue_items_json if last_perm_stamp else None),
            "postage": temp_stamp.postage_items_json
            if temp_stamp
            else (last_perm_stamp.postage_items_json if last_perm_stamp else None),
        },
    }


@app.post("/api/stamps")
def save_stamps_to_temp(req: StampRecordRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Saves/updates stamp stock in the temporary table until 6:00 PM promotion."""
    existing = db.query(TempStampStockRecord).filter(
        TempStampStockRecord.user_id == user.id,
    ).first()

    if existing:
        existing.stock_date = req.stock_date
        existing.revenue_items_json = req.revenue_items_json
        existing.postage_items_json = req.postage_items_json
        existing.revenue_total_cost = req.revenue_total_cost
        existing.postage_total_cost = req.postage_total_cost
        existing.grand_stamp_cost = req.grand_stamp_cost
        db.commit()
    else:
        try:
            db.add(
                TempStampStockRecord(
                    user_id=user.id,
                    stock_date=req.stock_date,
                    revenue_items_json=req.revenue_items_json,
                    postage_items_json=req.postage_items_json,
                    revenue_total_cost=req.revenue_total_cost,
                    postage_total_cost=req.postage_total_cost,
                    grand_stamp_cost=req.grand_stamp_cost,
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.query(TempStampStockRecord).filter(
                TempStampStockRecord.user_id == user.id,
            ).first()
            existing.stock_date = req.stock_date
            existing.revenue_items_json = req.revenue_items_json
            existing.postage_items_json = req.postage_items_json
            existing.revenue_total_cost = req.revenue_total_cost
            existing.postage_total_cost = req.postage_total_cost
            existing.grand_stamp_cost = req.grand_stamp_cost
            db.commit()

    return {
        "message": "Stamp stock saved to temporary staging (editable until 6:00 PM)",
        "grand_stamp_cost": req.grand_stamp_cost,
    }


@app.post("/api/records")
def save_daily_record_to_temp(
    req: DailyRecordRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Saves/updates user values in temp_daily_bo_records. Promoted to permanent table at 6:00 PM."""
    payload = req.model_dump()
    existing = db.query(TempDailyBORecord).filter(
        TempDailyBORecord.user_id == user.id,
    ).first()

    if existing:
        for k, v in payload.items():
            setattr(existing, k, v)
        db.commit()
        db.refresh(existing)
        saved = existing
    else:
        try:
            saved = TempDailyBORecord(user_id=user.id, **payload)
            db.add(saved)
            db.commit()
            db.refresh(saved)
        except IntegrityError:
            db.rollback()
            existing = db.query(TempDailyBORecord).filter(
                TempDailyBORecord.user_id == user.id,
            ).first()
            for k, v in payload.items():
                setattr(existing, k, v)
            db.commit()
            db.refresh(existing)
            saved = existing

    return {
        "message": "Saved to temporary table! You can edit values freely until 6:00 PM auto-submission.",
        "temp_id": saved.id,
    }


@app.get("/api/records/my-history")
def get_my_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    records = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id)
        .order_by(DailyBORecord.statement_date.desc())
        .all()
    )
    stamps = {
        s.stock_date: s.grand_stamp_cost
        for s in db.query(StampStockRecord).filter(StampStockRecord.user_id == user.id).all()
    }
    return [
        {
            "id": r.id,
            "date": str(r.statement_date),
            "opening_balance": r.opening_balance,
            "total_receipts": r.total_receipts,
            "total_payments": r.total_payments,
            "calculated_cb": r.calculated_cb,
            "actual_cash": r.actual_cash,
            "tally_status": r.tally_status,
            "stamp_total_cost": stamps.get(r.statement_date, 0.0),
        }
        for r in records
    ]


@app.get("/api/records/monthly-reports")
def get_my_monthly_reports(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Returns auto-tallied monthly reports covering 1st of the month up to yesterday."""
    generate_monthly_reports_up_to_yesterday()
    reports = (
        db.query(MonthlyBOReport)
        .filter(MonthlyBOReport.user_id == user.id)
        .order_by(MonthlyBOReport.report_month.desc())
        .all()
    )
    return [
        {
            "id": rep.id,
            "report_month": rep.report_month,
            "period_start": str(rep.period_start),
            "period_end": str(rep.period_end),
            "days_submitted": rep.days_submitted,
            "month_opening_balance": rep.month_opening_balance,
            "total_receipts": rep.total_receipts,
            "total_payments": rep.total_payments,
            "month_closing_balance": rep.month_closing_balance,
            "head_wise_receipts": rep.head_wise_receipts_json,
            "head_wise_payments": rep.head_wise_payments_json,
            "total_stamp_closing_value": rep.total_stamp_closing_value,
        }
        for rep in reports
    ]


@app.get("/api/records/monthly/excel")
def download_monthly_excel(
    year: int,
    month: int,
    target_user_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Downloads the 31-day consolidated monthly BO Excel register for any month."""
    uid = target_user_id if (user.role == "ADMIN" and target_user_id) else user.id
    owner = db.query(User).filter(User.id == uid).first()
    if not owner:
        raise HTTPException(status_code=404, detail="User not found")

    records = (
        db.query(DailyBORecord)
        .filter(
            DailyBORecord.user_id == uid,
            extract("year", DailyBORecord.statement_date) == year,
            extract("month", DailyBORecord.statement_date) == month,
        )
        .all()
    )
    stamps = (
        db.query(StampStockRecord)
        .filter(
            StampStockRecord.user_id == uid,
            extract("year", StampStockRecord.stock_date) == year,
            extract("month", StampStockRecord.stock_date) == month,
        )
        .all()
    )
    records_by_day = {r.statement_date.day: r for r in records}
    stamps_by_day = {s.stock_date.day: s for s in stamps}

    user_dict = {"full_name": owner.full_name, "bo_name": owner.bo_name, "bo_code": owner.bo_code}
    excel_buf = build_monthly_excel_workbook(user_dict, year, month, records_by_day, stamps_by_day)
    disposition = build_content_disposition(owner.full_name, f"{calendar.month_name[month]}_{year}")

    return StreamingResponse(
        excel_buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


@app.get("/api/records/{record_id}/excel")
def download_record_excel(record_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rec = db.query(DailyBORecord).filter(DailyBORecord.id == record_id).first()
    if not rec or (user.role != "ADMIN" and rec.user_id != user.id):
        raise HTTPException(status_code=404, detail="Record not found")

    owner = db.query(User).filter(User.id == rec.user_id).first()
    stamp_rec = db.query(StampStockRecord).filter(
        StampStockRecord.user_id == rec.user_id,
        StampStockRecord.stock_date == rec.statement_date,
    ).first()

    user_dict = {"full_name": owner.full_name, "bo_name": owner.bo_name, "bo_code": owner.bo_code}
    tally_dict = {
        "statement_date": rec.statement_date,
        "opening_balance": rec.opening_balance,
        "receipts_json": rec.receipts_json,
        "payments_json": rec.payments_json,
        "total_receipts": rec.total_receipts,
        "total_payments": rec.total_payments,
        "calculated_cb": rec.calculated_cb,
        "actual_cash": rec.actual_cash,
        "boda_balance": rec.boda_balance,
        "excess_shortage": rec.excess_shortage,
        "tally_status": rec.tally_status,
        "remarks": rec.remarks,
    }
    stamp_dict = (
        {
            "revenue_items_json": stamp_rec.revenue_items_json,
            "postage_items_json": stamp_rec.postage_items_json,
            "revenue_total_cost": stamp_rec.revenue_total_cost,
            "postage_total_cost": stamp_rec.postage_total_cost,
            "grand_stamp_cost": stamp_rec.grand_stamp_cost,
        }
        if stamp_rec
        else None
    )

    excel_buf = build_excel_workbook(user_dict, tally_dict, stamp_dict)
    disposition = build_content_disposition(owner.full_name, str(rec.statement_date))
    return StreamingResponse(
        excel_buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


# ==============================================================================
# ADMIN ENDPOINTS
# ==============================================================================
@app.get("/api/admin/users")
def admin_all_users(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    users = db.query(User).filter(User.role == "USER").all()
    today_str = str(date.today())
    submitted_perm_ids = {
        r.user_id for r in db.query(DailyBORecord).filter(DailyBORecord.statement_date == date.today()).all()
    }
    draft_temp_ids = {
        t.user_id for t in db.query(TempDailyBORecord).filter(TempDailyBORecord.statement_date == date.today()).all()
    }
    return [
        {
            "id": u.id,
            "full_name": u.full_name,
            "bo_name": u.bo_name,
            "bo_code": u.bo_code,
            "email": u.email,
            "phone": u.phone,
            "submitted_today": u.id in submitted_perm_ids,
            "in_temp_staging": u.id in draft_temp_ids,
            "today": today_str,
        }
        for u in users
    ]


@app.get("/api/admin/users/{target_user_id}/history")
def admin_user_history(target_user_id: int, admin: User = Depends(get_admin_user), db: Session = Depends(get_db)):
    target = db.query(User).filter(User.id == target_user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    records = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == target_user_id)
        .order_by(DailyBORecord.statement_date.desc())
        .all()
    )
    stamps = {
        s.stock_date: s.grand_stamp_cost
        for s in db.query(StampStockRecord).filter(StampStockRecord.user_id == target_user_id).all()
    }
    return {
        "user": {
            "full_name": target.full_name,
            "bo_name": target.bo_name,
            "bo_code": target.bo_code,
            "email": target.email,
            "phone": target.phone,
        },
        "records": [
            {
                "id": r.id,
                "date": str(r.statement_date),
                "opening_balance": r.opening_balance,
                "total_receipts": r.total_receipts,
                "total_payments": r.total_payments,
                "calculated_cb": r.calculated_cb,
                "actual_cash": r.actual_cash,
                "tally_status": r.tally_status,
                "stamp_total_cost": stamps.get(r.statement_date, 0.0),
            }
            for r in records
        ],
    }


app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")


@app.get("/")
def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))