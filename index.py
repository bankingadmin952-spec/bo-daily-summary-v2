import sys
from pathlib import Path

# Ensure backend/ imports resolve cleanly on Vercel
sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from backend.main import app  # noqa: E402, F401