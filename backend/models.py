from sqlalchemy import Column, Integer, String, Float, Date, DateTime, ForeignKey, JSON, Text, UniqueConstraint
from sqlalchemy.sql import func
from database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    bo_name = Column(String(120), nullable=False)
    bo_code = Column(String(50), unique=True, nullable=False)
    email = Column(String(150), unique=True, index=True, nullable=False)
    phone = Column(String(20), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default="USER")
    initial_ob = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# --- TEMPORARY STAGING TABLES (User Editable Until 6:00 PM) ---

class TempDailyBORecord(Base):
    __tablename__ = "temp_daily_bo_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    statement_date = Column(Date, nullable=False)
    opening_balance = Column(Float, default=0.0)
    receipts_json = Column(JSON, nullable=False)
    payments_json = Column(JSON, nullable=False)
    total_receipts = Column(Float, default=0.0)
    total_payments = Column(Float, default=0.0)
    calculated_cb = Column(Float, default=0.0)
    actual_cash = Column(Float, default=0.0)
    boda_balance = Column(Float, default=0.0)
    excess_shortage = Column(Float, default=0.0)
    tally_status = Column(String(30), default="Pending")
    remarks = Column(Text, default="")
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TempStampStockRecord(Base):
    __tablename__ = "temp_stamp_stock_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    stock_date = Column(Date, nullable=False)
    revenue_items_json = Column(JSON, nullable=False)
    postage_items_json = Column(JSON, nullable=False)
    revenue_total_cost = Column(Float, default=0.0)
    postage_total_cost = Column(Float, default=0.0)
    grand_stamp_cost = Column(Float, default=0.0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# --- PERMANENT TABLES (Populated Automatically at 6:00 PM Daily) ---

class DailyBORecord(Base):
    __tablename__ = "daily_bo_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    statement_date = Column(Date, nullable=False)
    opening_balance = Column(Float, default=0.0)
    receipts_json = Column(JSON, nullable=False)
    payments_json = Column(JSON, nullable=False)
    total_receipts = Column(Float, default=0.0)
    total_payments = Column(Float, default=0.0)
    calculated_cb = Column(Float, default=0.0)
    actual_cash = Column(Float, default=0.0)
    boda_balance = Column(Float, default=0.0)
    excess_shortage = Column(Float, default=0.0)
    tally_status = Column(String(30), default="Pending")
    remarks = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class StampStockRecord(Base):
    __tablename__ = "stamp_stock_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    stock_date = Column(Date, nullable=False)
    revenue_items_json = Column(JSON, nullable=False)
    postage_items_json = Column(JSON, nullable=False)
    revenue_total_cost = Column(Float, default=0.0)
    postage_total_cost = Column(Float, default=0.0)
    grand_stamp_cost = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# --- MONTHLY REPORT TABLE (Auto-Tallied from 1st of Month up to Yesterday) ---

class MonthlyBOReport(Base):
    __tablename__ = "monthly_bo_reports"
    __table_args__ = (UniqueConstraint("user_id", "report_month", name="uq_user_report_month"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    report_month = Column(String(7), nullable=False)  # Format: "YYYY-MM"
    period_start = Column(Date, nullable=False)       # Always 1st of the month
    period_end = Column(Date, nullable=False)         # Up to yesterday (today - 1 day)
    days_submitted = Column(Integer, default=0)
    month_opening_balance = Column(Float, default=0.0)
    total_receipts = Column(Float, default=0.0)
    total_payments = Column(Float, default=0.0)
    month_closing_balance = Column(Float, default=0.0)
    head_wise_receipts_json = Column(JSON, nullable=False)
    head_wise_payments_json = Column(JSON, nullable=False)
    total_stamp_closing_value = Column(Float, default=0.0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())