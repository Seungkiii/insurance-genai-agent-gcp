"""Pytest configuration for local package imports."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]

# existing tests exercise features, not auth: run them unauthenticated (tests/test_auth.py turns it on)
os.environ.setdefault("AUTH_MODE", "disabled")
os.environ.setdefault("ENVIRONMENT", "test")

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
