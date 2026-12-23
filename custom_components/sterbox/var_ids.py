"""
Stałe identyfikatory zmiennych.

Każda zmienna ma pole „id” nadawane raz. Na nim opiera się unique_id encji, dlatego
nazwę i zmienne sterownika można zmieniać bez utraty encji.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from .const import (
    CIRCUIT_SCD, DOMAIN, ENTITY_BINARY_SENSOR, ENTITY_BUTTON, ENTITY_COVER, ENTITY_NUMBER,
    ENTITY_SENSOR, ENTITY_SWITCH, ENTITY_SWITCH_FB, VAR_CIRCUIT, VAR_COVER_UP,
    VAR_ENTITY_TYPE, VAR_ID, VAR_NAME, VAR_QUERY,
)

_VALID_ID = re.compile(r"[0-9a-f]{8}")

# Typ zmiennej → platforma HA, na której powstaje encja
_PLATFORM = {
    ENTITY_SENSOR: "sensor", ENTITY_BINARY_SENSOR: "binary_sensor", ENTITY_SWITCH: "switch",
    ENTITY_SWITCH_FB: "switch", ENTITY_BUTTON: "button", ENTITY_NUMBER: "number",
    ENTITY_COVER: "cover",
}


def var_platform(var: dict) -> str | None:
    return _PLATFORM.get(var.get(VAR_ENTITY_TYPE, ""))


def var_unique_id(entry_id: str, var: dict) -> str:
    """unique_id encji: sterbox_<id sterownika>_<id zmiennej>."""
    return f"{DOMAIN}_{entry_id}_{var[VAR_ID]}"


def _legacy_key(var: dict) -> str:
    """Obwód i zmienna; roletę rozpoznawała zmienna „góra”."""
    if var.get(VAR_ENTITY_TYPE) == ENTITY_COVER:
        circuit, query = CIRCUIT_SCD, var.get(VAR_COVER_UP, "")
    else:
        circuit, query = var.get(VAR_CIRCUIT, ""), var.get(VAR_QUERY, "")
    return f"{circuit}_{str(query).lower().replace(' ', '_')}"


def legacy_unique_id(entry_id: str, var: dict) -> str:
    """unique_id używane do wersji 1.1.x."""
    return f"{DOMAIN}_{entry_id}_{_legacy_key(var)}"


def ids_complete(variables: list[dict]) -> bool:
    ids = [v.get(VAR_ID) for v in variables]
    return len(set(ids)) == len(ids) and all(_is_valid(i) for i in ids)


def migration_ids(entry_id: str, variables: list[dict]) -> list[dict]:
    """
    Numery dla zmiennych sprzed 1.2.0. Wyliczone, a nie losowe: gdyby zapis przerwał
    zanik zasilania, powtórzone przejście da te same numery i encje się nie zgubią.
    """
    used = {v[VAR_ID] for v in variables if _is_valid(v.get(VAR_ID))}
    result = []
    for var in variables:
        if _is_valid(var.get(VAR_ID)):
            result.append(var)
            continue
        attempt = 0
        while True:
            text = f"{legacy_unique_id(entry_id, var)}#{attempt}"
            candidate = hashlib.sha256(text.encode()).hexdigest()[:8]
            if candidate not in used:
                break
            attempt += 1
        used.add(candidate)
        result.append({VAR_ID: candidate, **{k: v for k, v in var.items() if k != VAR_ID}})
    return result


def assign_ids(new_vars: list[dict], old_vars: list[dict]) -> list[dict]:
    """
    Uzupełnia numery na liście zapisywanej z panelu lub importu.
    Zmienna zachowuje numer rozpoznana kolejno: po numerze, nazwie, obwodzie.
    Pozostałe dostają numer z pliku (jeśli jest wolny) albo nowy.
    """
    old_ids  = {v[VAR_ID] for v in old_vars if v.get(VAR_ID)}
    free     = dict.fromkeys(old_ids)            # stare numery jeszcze nieprzypisane
    assigned: dict[int, str] = {}

    for i, var in enumerate(new_vars):
        if var.get(VAR_ID) in free:
            assigned[i] = var[VAR_ID]
            del free[var[VAR_ID]]

    def _match(key: Any) -> None:
        known: dict[str, str] = {}
        for old in old_vars:
            if old.get(VAR_ID) in free:
                known.setdefault(key(old), old[VAR_ID])
        for i, var in enumerate(new_vars):
            if i not in assigned and (var_id := known.pop(key(var), None)):
                assigned[i] = var_id
                del free[var_id]

    _match(lambda v: v.get(VAR_NAME))
    _match(lambda v: (var_platform(v), _legacy_key(v)))

    used = old_ids | set(assigned.values())
    for i, var in enumerate(new_vars):
        if i in assigned:
            continue
        candidate = var.get(VAR_ID)
        while not _is_valid(candidate) or candidate in used:
            candidate = secrets.token_hex(4)
        used.add(candidate)
        assigned[i] = candidate

    return [
        {VAR_ID: assigned[i], **{k: v for k, v in var.items() if k != VAR_ID}}
        for i, var in enumerate(new_vars)
    ]


def _is_valid(value: Any) -> bool:
    return isinstance(value, str) and _VALID_ID.fullmatch(value) is not None
