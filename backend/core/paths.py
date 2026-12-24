"""Resolve checkout-relative defaults independently of module locations."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
