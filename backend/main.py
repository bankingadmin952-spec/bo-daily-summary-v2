import calendar
import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, date, timezone
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Depends, HTTPException, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import extract, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from passlib.context import CryptContext
from jose import jwt, JWTError

from database import Base, engine, get_db, SessionLocal
from models import (
    User,
    TempDailyBORecord,
    DailyBORecord,
    MonthlyBOReport,
)
from excel_email import (
    build_excel_workbook,
    build_monthly_excel_workbook,
    dispatch_daily_emails,
    dispatch_monthly_emails,
    send_password_reset_otp_email,
)
from scheduler import (
    start_scheduler,
    scheduler,
    promote_temp_to_permanent,
    upsert_temp_into_permanent,
    build_stamp_dict_from_json,
    generate_monthly_reports_up_to_yesterday,
)


def build_content_disposition(raw_name: str, suffix: str) -> str:
    """Builds an ASCII + UTF-8 RFC 5987 Content-Disposition header safe for Unicode names."""
    ascii_base = re.sub(r"[^A-Za-z0-9_-]", "_", raw_name).strip("_") or "BO_Report"
    ascii_filename = f"{ascii_base}_{suffix}.xlsx"
    utf8_filename = quote(f"{raw_name.replace(' ', '_')}_{suffix}.xlsx")
    return f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{utf8_filename}'


def send_all_monthly_excel_emails(target_year: int | None = None, target_month: int | None = None):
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
            records_by_day = {r.statement_date.day: r for r in records}

            class _DayStamp:
                def __init__(self, rev_cost, pos_cost):
                    self.revenue_total_cost = rev_cost
                    self.postage_total_cost = pos_cost

            stamps_by_day = {}
            for r in records:
                s_dict = build_stamp_dict_from_json(r.stamp_stock_json, r.stamp_total_cost)
                if s_dict:
                    stamps_by_day[r.statement_date.day] = _DayStamp(
                        s_dict["revenue_total_cost"], s_dict["postage_total_cost"]
                    )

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
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as db_init_err:
        print(f"[Startup DB Warning] {db_init_err}")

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

# Allow Android APK (Capacitor / PWA / WebView) and local/cloud origins to access API & download headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

SECRET_KEY = os.getenv("JWT_SECRET_KEY", "secret_key_2026")
ALGORITHM = "HS256"
ADMIN_INVITE_CODE = os.getenv("ADMIN_INVITE_CODE", "POST2026")

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    bo_name: str = Field(..., min_length=2, max_length=120)
    bo_code: str = Field(..., min_length=2, max_length=50)
    email: EmailStr
    phone: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=6)
    initial_ob: float = Field(default=0.0, ge=0.0)
    initial_stamps_json: dict | None = None
    role: str = "USER"
    invite_code: str = ""


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    role: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    role: str = "USER"


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    role: str = "USER"
    otp: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=6)


class ProfileUpdateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    bo_name: str = Field(..., min_length=2, max_length=120)
    bo_code: str = Field(..., min_length=2, max_length=50)
    phone: str = Field(..., min_length=8, max_length=20)
    initial_ob: float = Field(default=0.0, ge=0.0)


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
    stamp_stock_json: dict | None = None
    stamp_total_count: int = 0
    stamp_total_cost: float = 0.0
    remarks: str = ""
    commit_to_permanent: bool = True


class StampOnlyRequest(BaseModel):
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


def cascade_recalculate_following_days(db: Session, user_id: int, from_date: date):
    """Ripples updated Closing Balance into subsequent days' Opening Balances in the Permanent Table."""
    records = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user_id, DailyBORecord.statement_date >= from_date)
        .order_by(DailyBORecord.statement_date.asc())
        .all()
    )
    if len(records) < 2:
        return

    for i in range(1, len(records)):
        prev_cb = float(records[i - 1].calculated_cb)
        cur = records[i]
        cur.opening_balance = prev_cb
        pure_receipts = sum(float(v or 0) for v in (cur.receipts_json or {}).values())
        cur.total_receipts = round(prev_cb + pure_receipts, 2)
        cur.calculated_cb = round(cur.total_receipts - float(cur.total_payments or 0), 2)
        cur.excess_shortage = round(float(cur.actual_cash or 0) - cur.calculated_cb, 2)
        if abs(cur.excess_shortage) < 0.005:
            cur.tally_status = "Tallied"
        elif cur.excess_shortage > 0:
            cur.tally_status = "Excess Cash"
        else:
            cur.tally_status = "Shortage"


# ==============================================================================
# AUTH & PROFILE ENDPOINTS
# ==============================================================================
@app.post("/api/auth/register")
def register_user(req: RegisterRequest, db: Session = Depends(get_db)):
    clean_role = req.role.strip().upper()
    clean_email = str(req.email).strip().lower()

    if clean_role == "ADMIN" and req.invite_code != ADMIN_INVITE_CODE:
        raise HTTPException(status_code=403, detail="Invalid Admin Invite Code")

    if db.query(User).filter(func.lower(User.email) == clean_email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    if db.query(User).filter(func.lower(User.bo_code) == req.bo_code.strip().lower()).first():
        raise HTTPException(status_code=400, detail="BO Code already registered")

    user = User(
        full_name=req.full_name.strip(),
        bo_name=req.bo_name.strip(),
        bo_code=req.bo_code.strip(),
        email=clean_email,
        phone=req.phone.strip(),
        password_hash=pwd_context.hash(req.password),
        role=clean_role,
        initial_ob=req.initial_ob,
        initial_stamps_json=req.initial_stamps_json,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return {"message": "Registration successful", "token": create_token(user), "role": user.role}


@app.post("/api/auth/login")
def login_user(req: LoginRequest, db: Session = Depends(get_db)):
    clean_email = str(req.email).strip().lower()
    clean_role = req.role.strip().upper()
    user = (
        db.query(User)
        .filter(func.lower(User.email) == clean_email, func.upper(User.role) == clean_role)
        .first()
    )
    if not user or not pwd_context.verify(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email, password, or portal role")
    return {"token": create_token(user), "role": user.role}


@app.post("/api/auth/forgot-password")
def forgot_password(req: ForgotPasswordRequest, db: Session = Depends(get_db)):
    clean_email = str(req.email).strip().lower()
    clean_role = req.role.strip().upper()
    user = (
        db.query(User)
        .filter(func.lower(User.email) == clean_email, func.upper(User.role) == clean_role)
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="No account found with this email and portal role")

    otp_code = f"{secrets.randbelow(1000000):06d}"
    user.reset_otp_hash = pwd_context.hash(otp_code)
    user.reset_otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()

    try:
        send_password_reset_otp_email(user.email, user.full_name, user.bo_code, otp_code)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to send OTP email: {e}")

    return {"message": f"6-digit OTP sent to {user.email}. Valid for 10 minutes."}


@app.post("/api/auth/reset-password")
def reset_password(req: ResetPasswordRequest, db: Session = Depends(get_db)):
    clean_email = str(req.email).strip().lower()
    clean_role = req.role.strip().upper()
    user = (
        db.query(User)
        .filter(func.lower(User.email) == clean_email, func.upper(User.role) == clean_role)
        .first()
    )
    if not user or not user.reset_otp_hash or not user.reset_otp_expires_at:
        raise HTTPException(status_code=400, detail="No active OTP request found. Please request a new OTP.")

    expires_at = user.reset_otp_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if datetime.now(timezone.utc) > expires_at:
        user.reset_otp_hash = None
        user.reset_otp_expires_at = None
        db.commit()
        raise HTTPException(status_code=400, detail="OTP has expired. Please request a new one.")

    if not pwd_context.verify(req.otp.strip(), user.reset_otp_hash):
        raise HTTPException(status_code=400, detail="Invalid OTP code")

    user.password_hash = pwd_context.hash(req.new_password)
    user.reset_otp_hash = None
    user.reset_otp_expires_at = None
    db.commit()

    return {"message": "Password reset successful! You can now sign in with your new password."}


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
        "initial_stamps_json": user.initial_stamps_json,
    }


@app.put("/api/profile")
def update_profile(req: ProfileUpdateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.full_name = req.full_name.strip()
    user.bo_name = req.bo_name.strip()
    user.bo_code = req.bo_code.strip()
    user.phone = req.phone.strip()
    user.initial_ob = req.initial_ob
    db.commit()
    return {"message": "Profile updated successfully"}


# ==============================================================================
# VERCEL CRON ENDPOINTS
# ==============================================================================
@app.get("/api/cron/daily-6pm")
def cron_daily_6pm(authorization: str | None = Header(default=None)):
    verify_cron_auth(authorization)
    promote_temp_to_permanent()
    generate_monthly_reports_up_to_yesterday()
    return {"status": "End-of-day promotion and monthly rollup completed"}


@app.get("/api/cron/monthly-email")
def cron_monthly_email(authorization: str | None = Header(default=None)):
    verify_cron_auth(authorization)
    send_all_monthly_excel_emails()
    return {"status": "Monthly Excel emails dispatched"}


# ==============================================================================
# TEMP <-> PERMANENT TWO-WAY SYNC ENDPOINTS
# ==============================================================================
def _save_to_temp_table(db: Session, user_id: int, fields: dict) -> TempDailyBORecord:
    existing = db.query(TempDailyBORecord).filter(TempDailyBORecord.user_id == user_id).first()
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        db.commit()
        db.refresh(existing)
        return existing
    try:
        row = TempDailyBORecord(user_id=user_id, **fields)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except IntegrityError:
        db.rollback()
        existing = db.query(TempDailyBORecord).filter(TempDailyBORecord.user_id == user_id).first()
        for k, v in fields.items():
            setattr(existing, k, v)
        db.commit()
        db.refresh(existing)
        return existing


def _pull_date_into_temp(user: User, target_date: date, db: Session):
    """
    1. If Permanent Table already has pre-stored data for `target_date`, retrieve it into Temp Table.
    2. Else if Temp Table already has an unsaved draft for `target_date`, keep it.
    3. Else initialize a clean Temp Table row carrying forward prior Permanent CB & stamp stock (or 1st-of-month baseline).
    """
    perm_rec = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id, DailyBORecord.statement_date == target_date)
        .first()
    )
    temp_rec = (
        db.query(TempDailyBORecord)
        .filter(TempDailyBORecord.user_id == user.id, TempDailyBORecord.statement_date == target_date)
        .first()
    )

    if perm_rec:
        fields = {
            "statement_date": perm_rec.statement_date,
            "opening_balance": perm_rec.opening_balance,
            "receipts_json": perm_rec.receipts_json or {},
            "payments_json": perm_rec.payments_json or {},
            "total_receipts": perm_rec.total_receipts,
            "total_payments": perm_rec.total_payments,
            "calculated_cb": perm_rec.calculated_cb,
            "actual_cash": perm_rec.actual_cash,
            "boda_balance": perm_rec.boda_balance,
            "excess_shortage": perm_rec.excess_shortage,
            "tally_status": perm_rec.tally_status,
            "stamp_stock_json": perm_rec.stamp_stock_json,
            "stamp_total_count": perm_rec.stamp_total_count,
            "stamp_total_cost": perm_rec.stamp_total_cost,
            "remarks": perm_rec.remarks or "",
        }
        active_temp = _save_to_temp_table(db, user.id, fields)
        return {
            "date": str(target_date),
            "today": str(date.today()),
            "source_type": "permanent",
            "opening_balance": active_temp.opening_balance,
            "draft": {
                "receipts_json": active_temp.receipts_json,
                "payments_json": active_temp.payments_json,
                "actual_cash": active_temp.actual_cash,
                "boda_balance": active_temp.boda_balance,
                "remarks": active_temp.remarks,
            },
            "stamp": {
                "mode": "exact",
                "revenue": (active_temp.stamp_stock_json or {}).get("revenue"),
                "postage": (active_temp.stamp_stock_json or {}).get("postage"),
                "grand_stamp_cost": active_temp.stamp_total_cost,
            },
        }

    if temp_rec:
        return {
            "date": str(target_date),
            "today": str(date.today()),
            "source_type": "temp",
            "opening_balance": temp_rec.opening_balance,
            "draft": {
                "receipts_json": temp_rec.receipts_json,
                "payments_json": temp_rec.payments_json,
                "actual_cash": temp_rec.actual_cash,
                "boda_balance": temp_rec.boda_balance,
                "remarks": temp_rec.remarks,
            },
            "stamp": {
                "mode": "exact" if temp_rec.stamp_stock_json else "empty",
                "revenue": (temp_rec.stamp_stock_json or {}).get("revenue"),
                "postage": (temp_rec.stamp_stock_json or {}).get("postage"),
                "grand_stamp_cost": temp_rec.stamp_total_cost,
            },
        }

    prior_perm = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id, DailyBORecord.statement_date < target_date)
        .order_by(DailyBORecord.statement_date.desc(), DailyBORecord.id.desc())
        .first()
    )
    default_ob = prior_perm.calculated_cb if prior_perm else user.initial_ob

    if prior_perm and prior_perm.stamp_stock_json:
        stamp_payload = {
            "mode": "carry_forward",
            "revenue": prior_perm.stamp_stock_json.get("revenue"),
            "postage": prior_perm.stamp_stock_json.get("postage"),
            "grand_stamp_cost": prior_perm.stamp_total_cost,
        }
    elif user.initial_stamps_json:
        rev_i = user.initial_stamps_json.get("revenue", [])
        pos_i = user.initial_stamps_json.get("postage", [])
        stamp_payload = {
            "mode": "carry_forward",
            "revenue": rev_i,
            "postage": pos_i,
            "grand_stamp_cost": sum(float(x.get("cost", 0)) for x in rev_i + pos_i),
        }
    else:
        stamp_payload = {"mode": "empty", "revenue": None, "postage": None, "grand_stamp_cost": 0.0}

    return {
        "date": str(target_date),
        "today": str(date.today()),
        "source_type": "new",
        "opening_balance": default_ob,
        "draft": None,
        "stamp": stamp_payload,
    }


@app.get("/api/records/init-today")
def init_today(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    Default workspace load:
    - If an active draft exists in Temp Table for today, load it.
    - Otherwise, start a clean form carrying forward the latest Permanent Closing Balance
      & Stamp Stock without re-inserting already-promoted records back into Temp Table.
    """
    today = date.today()
    temp_rec = (
        db.query(TempDailyBORecord)
        .filter(TempDailyBORecord.user_id == user.id, TempDailyBORecord.statement_date == today)
        .first()
    )
    if temp_rec:
        return {
            "date": str(today),
            "today": str(today),
            "source_type": "temp",
            "opening_balance": temp_rec.opening_balance,
            "draft": {
                "receipts_json": temp_rec.receipts_json,
                "payments_json": temp_rec.payments_json,
                "actual_cash": temp_rec.actual_cash,
                "boda_balance": temp_rec.boda_balance,
                "remarks": temp_rec.remarks,
            },
            "stamp": {
                "mode": "exact" if temp_rec.stamp_stock_json else "empty",
                "revenue": (temp_rec.stamp_stock_json or {}).get("revenue"),
                "postage": (temp_rec.stamp_stock_json or {}).get("postage"),
                "grand_stamp_cost": temp_rec.stamp_total_cost,
            },
        }

    latest_perm = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id)
        .order_by(DailyBORecord.statement_date.desc(), DailyBORecord.id.desc())
        .first()
    )
    default_ob = latest_perm.calculated_cb if latest_perm else user.initial_ob

    if latest_perm and latest_perm.stamp_stock_json:
        stamp_payload = {
            "mode": "carry_forward",
            "revenue": latest_perm.stamp_stock_json.get("revenue"),
            "postage": latest_perm.stamp_stock_json.get("postage"),
            "grand_stamp_cost": latest_perm.stamp_total_cost,
        }
    elif user.initial_stamps_json:
        rev_i = user.initial_stamps_json.get("revenue", [])
        pos_i = user.initial_stamps_json.get("postage", [])
        stamp_payload = {
            "mode": "carry_forward",
            "revenue": rev_i,
            "postage": pos_i,
            "grand_stamp_cost": sum(float(x.get("cost", 0)) for x in rev_i + pos_i),
        }
    else:
        stamp_payload = {"mode": "empty", "revenue": None, "postage": None, "grand_stamp_cost": 0.0}

    return {
        "date": str(today),
        "today": str(today),
        "source_type": "new",
        "opening_balance": default_ob,
        "draft": None,
        "stamp": stamp_payload,
    }


@app.get("/api/records/by-date")
def get_record_by_date(target_date: date = Query(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _pull_date_into_temp(user, target_date, db)


@app.post("/api/stamps")
def save_stamps_in_temp(req: StampOnlyRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    total_qty = sum(int(i.get("close", 0)) for i in (req.revenue_items_json + req.postage_items_json))
    stamp_json = {"revenue": req.revenue_items_json, "postage": req.postage_items_json}

    existing = db.query(TempDailyBORecord).filter(TempDailyBORecord.user_id == user.id).first()
    if existing:
        existing.statement_date = req.stock_date
        existing.stamp_stock_json = stamp_json
        existing.stamp_total_count = total_qty
        existing.stamp_total_cost = req.grand_stamp_cost
        db.commit()
    else:
        _save_to_temp_table(
            db,
            user.id,
            {
                "statement_date": req.stock_date,
                "opening_balance": user.initial_ob,
                "receipts_json": {},
                "payments_json": {},
                "total_receipts": user.initial_ob,
                "total_payments": 0.0,
                "calculated_cb": user.initial_ob,
                "actual_cash": 0.0,
                "boda_balance": 0.0,
                "excess_shortage": 0.0,
                "tally_status": "Pending",
                "stamp_stock_json": stamp_json,
                "stamp_total_count": total_qty,
                "stamp_total_cost": req.grand_stamp_cost,
                "remarks": "",
            },
        )
    return {"message": "Stamp stock updated in Temp Table", "grand_stamp_cost": req.grand_stamp_cost}


@app.post("/api/records")
def save_or_update_record(
    req: DailyRecordRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    fields = {
        "statement_date": req.statement_date,
        "opening_balance": req.opening_balance,
        "receipts_json": req.receipts_json,
        "payments_json": req.payments_json,
        "total_receipts": req.total_receipts,
        "total_payments": req.total_payments,
        "calculated_cb": req.calculated_cb,
        "actual_cash": req.actual_cash,
        "boda_balance": req.boda_balance,
        "excess_shortage": req.excess_shortage,
        "tally_status": req.tally_status,
        "stamp_stock_json": req.stamp_stock_json,
        "stamp_total_count": req.stamp_total_count,
        "stamp_total_cost": req.stamp_total_cost,
        "remarks": req.remarks,
    }

    temp_row = _save_to_temp_table(db, user.id, fields)

    if req.commit_to_permanent:
        perm_row, email_result = upsert_temp_into_permanent(db, temp_row, send_email=True)
        cascade_recalculate_following_days(db, user.id, req.statement_date)
        db.commit()
        generate_monthly_reports_up_to_yesterday()

        if email_result and email_result.get("failed") and not email_result.get("sent"):
            raise HTTPException(
                status_code=500,
                detail=f"Saved to Permanent Table, but email failed: {'; '.join(email_result['failed'])}",
            )
        sent_list = ", ".join(email_result.get("sent", [])) if email_result else "recipients"
        return {
            "message": f"Updated in Permanent Table for {req.statement_date} & emailed: {sent_list}",
            "temp_id": temp_row.id,
            "permanent_id": perm_row.id,
        }

    return {
        "message": "Saved to Temp Table! Will auto-insert into Permanent Table at 6:00 PM or on Update press.",
        "temp_id": temp_row.id,
    }


@app.post("/api/records/send-email-now")
def send_email_now(target_date: date = Query(default=None), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    dt = target_date or date.today()
    rec = (
        db.query(TempDailyBORecord)
        .filter(TempDailyBORecord.user_id == user.id, TempDailyBORecord.statement_date == dt)
        .first()
    ) or (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id, DailyBORecord.statement_date == dt)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Please save your daily BO record first before sending email.")

    user_dict = {"full_name": user.full_name, "bo_name": user.bo_name, "bo_code": user.bo_code, "email": user.email}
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
    stamp_dict = build_stamp_dict_from_json(rec.stamp_stock_json, rec.stamp_total_cost)

    result = dispatch_daily_emails(user_dict, tally_dict, stamp_dict)
    if result and result.get("failed") and not result.get("sent"):
        raise HTTPException(status_code=500, detail=f"Email failed: {'; '.join(result['failed'])}")
    return {"message": f"Email sent to: {', '.join(result['sent'])}", "details": result}


@app.get("/api/records/my-history")
def get_my_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    records = (
        db.query(DailyBORecord)
        .filter(DailyBORecord.user_id == user.id)
        .order_by(DailyBORecord.statement_date.desc())
        .all()
    )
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
            "stamp_total_count": r.stamp_total_count,
            "stamp_total_cost": r.stamp_total_cost,
        }
        for r in records
    ]


@app.get("/api/records/monthly-reports")
def get_my_monthly_reports(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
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
    records_by_day = {r.statement_date.day: r for r in records}

    class _DayStamp:
        def __init__(self, rev_cost, pos_cost):
            self.revenue_total_cost = rev_cost
            self.postage_total_cost = pos_cost

    stamps_by_day = {}
    for r in records:
        s_dict = build_stamp_dict_from_json(r.stamp_stock_json, r.stamp_total_cost)
        if s_dict:
            stamps_by_day[r.statement_date.day] = _DayStamp(
                s_dict["revenue_total_cost"], s_dict["postage_total_cost"]
            )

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
    stamp_dict = build_stamp_dict_from_json(rec.stamp_stock_json, rec.stamp_total_cost)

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
                "stamp_total_count": r.stamp_total_count,
                "stamp_total_cost": r.stamp_total_cost,
            }
            for r in records
        ],
    }


@app.get("/frontend/sw.js")
def serve_service_worker():
    sw_file = FRONTEND_DIR / "sw.js"
    if sw_file.exists():
        return FileResponse(
            str(sw_file),
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/"},
        )
    raise HTTPException(status_code=404, detail="Service worker not found")


if FRONTEND_DIR.exists():
    app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")


@app.get("/")
def serve_index():
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"status": "Daily BO Summary v2.0 API running"}