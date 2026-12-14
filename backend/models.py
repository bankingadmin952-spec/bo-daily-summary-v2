from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Date,
    DateTime,
    Text,
    JSON,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    bo_name = Column(String(120), nullable=False)
    bo_code = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(150), unique=True, nullable=False, index=True)
    phone = Column(String(20), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default="USER", nullable=False)
    initial_ob = Column(Float, default=0.0, nullable=False)
    initial_stamps_json = Column(JSON, nullable=True)
    reset_otp_hash = Column(String(255), nullable=True)
    reset_otp_expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    temp_records = relationship("TempDailyBORecord", back_populates="user", cascade="all, delete-orphan")
    permanent_records = relationship("DailyBORecord", back_populates="user", cascade="all, delete-orphan")
    monthly_reports = relationship("MonthlyBOReport", back_populates="user", cascade="all, delete-orphan")


class TempDailyBORecord(Base):
    __tablename__ = "temp_daily_bo_records"
    __table_args__ = (UniqueConstraint("user_id", name="uq_temp_user_single_slot"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    statement_date = Column(Date, nullable=False, index=True)
    opening_balance = Column(Float, default=0.0, nullable=False)
    receipts_json = Column(JSON, nullable=False)
    payments_json = Column(JSON, nullable=False)
    total_receipts = Column(Float, default=0.0, nullable=False)
    total_payments = Column(Float, default=0.0, nullable=False)
    calculated_cb = Column(Float, default=0.0, nullable=False)
    actual_cash = Column(Float, default=0.0, nullable=False)
    boda_balance = Column(Float, default=0.0, nullable=False)
    excess_shortage = Column(Float, default=0.0, nullable=False)
    tally_status = Column(String(30), default="Tallied", nullable=False)
    stamp_stock_json = Column(JSON, nullable=True)
    stamp_total_count = Column(Integer, default=0, nullable=False)
    stamp_total_cost = Column(Float, default=0.0, nullable=False)
    remarks = Column(Text, default="")
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user = relationship("User", back_populates="temp_records")


class DailyBORecord(Base):
    __tablename__ = "daily_bo_records"
    __table_args__ = (UniqueConstraint("user_id", "statement_date", name="uq_perm_user_date"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    statement_date = Column(Date, nullable=False, index=True)
    opening_balance = Column(Float, default=0.0, nullable=False)
    receipts_json = Column(JSON, nullable=False)
    payments_json = Column(JSON, nullable=False)
    total_receipts = Column(Float, default=0.0, nullable=False)
    total_payments = Column(Float, default=0.0, nullable=False)
    calculated_cb = Column(Float, default=0.0, nullable=False)
    actual_cash = Column(Float, default=0.0, nullable=False)
    boda_balance = Column(Float, default=0.0, nullable=False)
    excess_shortage = Column(Float, default=0.0, nullable=False)
    tally_status = Column(String(30), default="Tallied", nullable=False)
    stamp_stock_json = Column(JSON, nullable=True)
    stamp_total_count = Column(Integer, default=0, nullable=False)
    stamp_total_cost = Column(Float, default=0.0, nullable=False)
    remarks = Column(Text, default="")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user = relationship("User", back_populates="permanent_records")


class MonthlyBOReport(Base):
    __tablename__ = "monthly_bo_reports"
    __table_args__ = (UniqueConstraint("user_id", "report_month", name="uq_monthly_user_month"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    report_month = Column(String(7), nullable=False, index=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    days_submitted = Column(Integer, default=0, nullable=False)
    month_opening_balance = Column(Float, default=0.0, nullable=False)
    total_receipts = Column(Float, default=0.0, nullable=False)
    total_payments = Column(Float, default=0.0, nullable=False)
    month_closing_balance = Column(Float, default=0.0, nullable=False)
    head_wise_receipts_json = Column(JSON, nullable=False)
    head_wise_payments_json = Column(JSON, nullable=False)
    total_stamp_closing_value = Column(Float, default=0.0, nullable=False)
    generated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user = relationship("User", back_populates="monthly_reports")