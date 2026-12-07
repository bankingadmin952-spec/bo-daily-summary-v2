import sys
from pathlib import Path

# Make backend/ modules (database, models, scheduler, excel_email) importable
ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

from backend.main import app  # noqa: E402, F401