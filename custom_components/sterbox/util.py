"""Wspólne funkcje pomocnicze."""
from __future__ import annotations
import json
import os
from functools import lru_cache
from urllib.parse import quote

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DEFAULT_TIMEOUT


@lru_cache(maxsize=1)
def get_manifest_version() -> str:
    """Czyta wersję z manifest.json (cache — plik nie zmienia się w trakcie działania)."""
    try:
        path = os.path.join(os.path.dirname(__file__), "manifest.json")
        with open(path) as f:
            return json.load(f).get("version", "unknown")
    except Exception:
        return "unknown"


async def async_check_connection(hass: HomeAssistant, host: str, password: str) -> str | None:
    """
    Sprawdza, czy Sterbox odpowiada i przyjmuje hasło.
    Zwraca None gdy OK, albo klucz błędu: "cannot_connect" / "invalid_auth".
    """
    session = async_get_clientsession(hass)
    timeout = aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT)
    try:
        async with session.get(f"http://{host}/", timeout=timeout):
            pass
        if password:
            url = f"http://{host}/u7.cgi?q0={quote(password, safe='')}"
            async with session.get(url, timeout=timeout) as resp:
                if resp.status != 200:
                    return "invalid_auth"
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return "cannot_connect"
    return None
