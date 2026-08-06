"""Wspólne funkcje pomocnicze."""
from __future__ import annotations
import json
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def get_manifest_version() -> str:
    """Czyta wersję z manifest.json (cache — plik nie zmienia się w trakcie działania)."""
    try:
        path = os.path.join(os.path.dirname(__file__), "manifest.json")
        with open(path) as f:
            return json.load(f).get("version", "unknown")
    except Exception:
        return "unknown"
