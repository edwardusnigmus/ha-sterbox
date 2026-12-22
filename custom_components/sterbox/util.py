"""Wspólne funkcje pomocnicze."""
from __future__ import annotations
import json
import os
from functools import lru_cache
from urllib.parse import quote

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CIRCUIT_GCD, DEFAULT_TIMEOUT


@lru_cache(maxsize=1)
def get_manifest_version() -> str:
    """Czyta wersję z manifest.json (cache — plik nie zmienia się w trakcie działania)."""
    try:
        path = os.path.join(os.path.dirname(__file__), "manifest.json")
        with open(path) as f:
            return json.load(f).get("version", "unknown")
    except Exception:
        return "unknown"


PROBE_OK         = "ok"          # sterownik podaje dane, więc sesja działa
PROBE_NO_SESSION = "no_session"  # przyjmuje połączenie, ale nie odpowiada
PROBE_PAGE       = "page"        # strona HTML zamiast danych
PROBE_FAILED     = "failed"      # brak połączenia lub timeout — nic nie wiadomo


async def async_probe_session(
    session: aiohttp.ClientSession, host: str, circuit: str, query: str, limit: float
) -> str:
    """
    Odczyt kontrolny: niczego nie zmienia, a pokazuje, czy sesja działa.
    Z sesją sterownik zwraca wartość albo „er” (także dla nieistniejącej zmiennej),
    bez sesji pustą stronę lub zamyka połączenie.
    """
    url = f"http://{host}/@{circuit}?{quote(query, safe='')}&"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=limit)) as resp:
            if resp.status != 200:
                return PROBE_FAILED
            text = (await resp.text(errors="replace")).strip()
    except aiohttp.ClientConnectorError:
        return PROBE_FAILED
    except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError):
        return PROBE_NO_SESSION
    except (aiohttp.ClientError, TimeoutError):
        return PROBE_FAILED
    if not text:
        return PROBE_NO_SESSION
    return PROBE_PAGE if "<" in text else PROBE_OK


async def async_check_connection(hass: HomeAssistant, host: str, password: str) -> str | None:
    """
    Sprawdza, czy Sterbox odpowiada i czy po zalogowaniu podaje dane.
    Zwraca None gdy OK, albo klucz błędu: "cannot_connect" / "invalid_auth".
    """
    session = async_get_clientsession(hass)
    if password:
        url = f"http://{host}/u7.cgi?q0={quote(password, safe='')}"
        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT)
            ) as resp:
                if resp.status != 200:
                    return "invalid_auth"
        except aiohttp.ClientConnectorError:
            return "cannot_connect"
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError):
            pass  # połączenie jest, o haśle rozstrzygnie odczyt
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return "cannot_connect"
    # Sterownik może odpowiedzieć 200 także na złe hasło, dlatego decyduje odczyt
    try:
        result = await async_probe_session(session, host, CIRCUIT_GCD, "ha_test", DEFAULT_TIMEOUT)
    except ValueError:
        return "cannot_connect"
    if result == PROBE_OK:
        return None
    return "cannot_connect" if result == PROBE_FAILED else "invalid_auth"
