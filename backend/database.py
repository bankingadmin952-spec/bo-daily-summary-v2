import ssl
from pathlib import Path
from dotenv import load_dotenv

# MUST happen BEFORE importing backend.config so settings reads the updated .env
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from backend.config import settings

connect_args = {}
if settings.DATABASE_URL and "tidbcloud.com" in settings.DATABASE_URL:
    connect_args["ssl"] = ssl.create_default_context()

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    pool_recycle=300,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()