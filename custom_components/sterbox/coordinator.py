"""Coordinator Sterbox — async odpytywanie z priorytetami."""
from __future__ import annotations
import asyncio
import logging
import time
from datetime import datetime
from datetime import timedelta
from typing import Any
from urllib.parse import quote
import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from .const import (
    CIRCUIT_GCD, CONF_FAILURE_THRESHOLD, CONF_HOST, CONF_INTERVAL_HIGH, CONF_INTERVAL_LOW,
    CONF_INTERVAL_MEDIUM, CONF_PASSWORD, CONF_REAUTH_INTERVAL, CONF_REST_DELAY, CONF_VARS,
    DEFAULT_FAILURE_THRESHOLD, DEFAULT_INTERVAL_HIGH, DEFAULT_INTERVAL_LOW, DEFAULT_INTERVAL_MEDIUM,
    DEFAULT_REAUTH_INTERVAL, DEFAULT_REST_DELAY, DEFAULT_TIMEOUT,
    DOMAIN, ENTITY_COVER, ENTITY_SWITCH_FB, MAX_VARS_PER_REQUEST,
    OFFLINE_AFTER, OFFLINE_RETRY_DELAY,
    PRIORITY_DEFAULT, PRIORITY_HIGH, PRIORITY_LOW, PRIORITY_MEDIUM,
    VAR_CIRCUIT, VAR_COVER_FB_DN, VAR_COVER_FB_UP, VAR_COVER_STATE_DN, VAR_COVER_STATE_UP,
    VAR_ENTITY_TYPE, VAR_FEEDBACK_QUERY, VAR_NAME, VAR_PRIORITY,
    VAR_QUERY, VAR_COVER_UP, VAR_COVER_DOWN, READ_CIRCUITS,
    CIRCUIT_SCD, VAR_COVER_STOP, VAR_COVER_VAL_DOWN, VAR_COVER_VAL_STOP, VAR_COVER_VAL_UP,
    CIRCUIT_GCA, LOGIN_RETRY_MAX, READ_ERROR_LIMIT, SIGNAL_LIVE_UPDATE, WRITE_MAX_DELAY,
)
from .util import PROBE_NO_SESSION, async_probe_session
from .write_queue import (
    KIND_MOVE, KIND_OTHER, KIND_STOP,
    WRITE_EXPIRED, WRITE_OK, WRITE_REJECTED, WRITE_SUPERSEDED, WRITE_UNCONFIRMED,
    Command, WriteQueue,
)

_LOGGER = logging.getLogger(__name__)


class _NoReplyError(aiohttp.ClientError):
    """Połączenie zerwane po wysłaniu polecenia."""


async def _no_resend(
    request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
) -> aiohttp.ClientResponse:
    """
    aiohttp sam powtarza GET, gdy serwer zerwie połączenie bez odpowiedzi.
    Przy zapisie oznacza to drugi impuls, dlatego zamieniamy wyjątek na taki,
    którego aiohttp nie ponawia.
    """
    try:
        return await handler(request)
    except aiohttp.ClientConnectorError:
        raise  # nie było połączenia, więc polecenie nie wyszło
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as err:
        raise _NoReplyError(str(err)) from err


_PRIORITY_ORDER = {PRIORITY_HIGH: 0, PRIORITY_MEDIUM: 1, PRIORITY_LOW: 2}


def _extract_read_vars(all_vars: list[dict]) -> dict[str, list[dict]]:
    """
    Wyciąga zmienne odczytu pogrupowane po priorytecie.
    Zwraca: {"high": [...], "medium": [...], "low": [...]}

    Deduplikacja po (circuit, query): ten sam obwód jest odpytywany raz,
    a odczytana wartość trafia do WSZYSTKICH encji, które go używają
    (lista "names"). Wspólny obwód trafia do najszybszego z ich priorytetów.
    """
    entries: dict[tuple[str, str], dict] = {}

    def _add(circuit: str, query: str, name: str, priority: str) -> None:
        key = (circuit, query)
        entry = entries.get(key)
        if entry is None:
            entries[key] = {
                VAR_NAME: name, VAR_CIRCUIT: circuit, VAR_QUERY: query,
                "names": [name], "_priority": priority,
            }
            return
        if name not in entry["names"]:
            entry["names"].append(name)
        if _PRIORITY_ORDER[priority] < _PRIORITY_ORDER[entry["_priority"]]:
            entry["_priority"] = priority

    for var in all_vars:
        etype    = var.get(VAR_ENTITY_TYPE, "")
        priority = var.get(VAR_PRIORITY, PRIORITY_DEFAULT)
        if priority not in _PRIORITY_ORDER:
            priority = PRIORITY_HIGH

        if etype == ENTITY_COVER:
            for field, suffix in (
                (VAR_COVER_STATE_UP, "state_up"), (VAR_COVER_STATE_DN, "state_dn"),
                (VAR_COVER_FB_UP, "fb_up"),       (VAR_COVER_FB_DN, "fb_dn"),
            ):
                if var.get(field):
                    _add(CIRCUIT_GCD, var[field], f"{var[VAR_NAME]}_{suffix}", priority)
        elif etype == ENTITY_SWITCH_FB:
            fb = var.get(VAR_FEEDBACK_QUERY, "")
            if fb:
                _add(CIRCUIT_GCD, fb, var[VAR_NAME], priority)
        elif var.get(VAR_CIRCUIT) in READ_CIRCUITS:
            _add(var[VAR_CIRCUIT], var[VAR_QUERY], var[VAR_NAME], priority)

    buckets: dict[str, list[dict]] = {PRIORITY_HIGH: [], PRIORITY_MEDIUM: [], PRIORITY_LOW: []}
    for entry in entries.values():
        buckets[entry.pop("_priority")].append(entry)
    return buckets


class SterboxCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """
    Coordinator z trzema priorytetami odpytywania.
    high   → co interval_high sekund   (domyślnie 1s)
    medium → co interval_medium sekund (domyślnie 5s)
    low    → co interval_low sekund    (domyślnie 10s)
    """

    config_entry: SterboxConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        config   = {**entry.data, **(entry.options or {})}
        entry_id = entry.entry_id
        self.host     = config[CONF_HOST]
        self.password = config[CONF_PASSWORD]
        self._timeout = aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT)
        self._authenticated = False
        self._auth_lock = asyncio.Lock()
        # Logowanie jest skuteczne dopiero, gdy po nim przyjdą dane
        self._login_unproven = False
        self._login_failures = 0
        self._next_login     = 0.0   # time.monotonic(); wcześniej odczyt się nie loguje
        self._all_vars: list[dict] = config.get(CONF_VARS, [])
        self._writes = WriteQueue(hass, self.host, self._send_command)
        self._error_counters: dict[str, int] = {}
        # Wyniki odczytów z bieżącego cyklu: (zmienna, surowa wartość, czy poprawna)
        self._cycle_reads: list[tuple[dict, str, bool]] = []
        # Zmienne bez poprawnej wartości: {"gcd?ports17": "er"} (panel, diagnostyka)
        self.read_errors: dict[str, str] = {}
        # Ruch rolet ustalony przez encje: {"Roleta": {"moving": "up"|"down"|None, "last": ...}}
        self.cover_motion: dict[str, dict[str, str | None]] = {}
        self._rest_delay       = config.get(CONF_REST_DELAY, DEFAULT_REST_DELAY)
        self._reauth_interval  = int(config.get(CONF_REAUTH_INTERVAL, DEFAULT_REAUTH_INTERVAL))
        self._reauth_task: asyncio.Task | None = None
        self._failure_threshold   = int(config.get(CONF_FAILURE_THRESHOLD, DEFAULT_FAILURE_THRESHOLD))
        self._consecutive_failures = 0
        # Wykrywanie zaniku sterownika
        self._contact   = False  # w bieżącym cyklu przyszła poprawna odpowiedź
        self._link_down = False  # w bieżącym cyklu brak połączenia lub logowania
        self._failing_since: float | None = None  # początek serii nieudanych odczytów
        self._offline   = False
        # Statystyki autoryzacji
        self._last_auth_time:   datetime | None = None
        self._last_auth_reason: str = "startup"
        self._auth_count:       int = 0

        # Interwały dla priorytetów
        self._intervals = {
            PRIORITY_HIGH:   config.get(CONF_INTERVAL_HIGH,   DEFAULT_INTERVAL_HIGH),
            PRIORITY_MEDIUM: config.get(CONF_INTERVAL_MEDIUM, DEFAULT_INTERVAL_MEDIUM),
            PRIORITY_LOW:    config.get(CONF_INTERVAL_LOW,    DEFAULT_INTERVAL_LOW),
        }

        # Buckets zmiennych odczytu
        self._buckets = _extract_read_vars(config.get(CONF_VARS, []))

        # Czas następnego odpytania dla każdego bucketu
        now = time.monotonic()
        self._next_poll = {
            PRIORITY_HIGH:   now,
            PRIORITY_MEDIUM: now,
            PRIORITY_LOW:    now,
        }

        # DataUpdateCoordinator z interwałem = najkrótszy z priorytetów
        # Używamy go tylko do zarządzania stanem (last_update_success, listeners)
        # Faktyczne odpytywanie robimy sami w _async_update_data
        super().__init__(
            hass, _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry_id}",
            update_interval=timedelta(seconds=self._intervals[PRIORITY_HIGH]),
            # Encje odświeżają stan tylko gdy dane faktycznie się zmieniły
            # (przy odpytywaniu co 1 s to duża oszczędność dla HA)
            always_update=False,
        )

    def update_vars(self, new_vars: list[dict], new_intervals: dict | None = None) -> None:
        """Aktualizuje zmienne i opcjonalnie interwały bez restartu."""
        self._all_vars = new_vars
        self._buckets = _extract_read_vars(new_vars)
        if new_intervals:
            self._intervals.update(new_intervals)
        total = sum(len(b) for b in self._buckets.values())
        _LOGGER.info("[%s] vars updated: %d read queries across buckets", self.host, total)

    def apply_runtime_options(self, rest_delay: float, failure_threshold: int) -> None:
        """Ustawienia, które działają od razu — bez przeładowania integracji."""
        self._rest_delay        = float(rest_delay)
        self._failure_threshold = int(failure_threshold)

    @property
    def offline_after(self) -> float:
        """
        Czas bez poprawnego odczytu, po którym encje stają się niedostępne.
        Co najmniej OFFLINE_AFTER; wyższa tolerancja błędów może go wydłużyć.
        """
        return max(OFFLINE_AFTER, self._failure_threshold * self._intervals[PRIORITY_HIGH])

    @property
    def read_vars(self) -> list[dict]:
        """Wszystkie zmienne odczytu — dla kompatybilności."""
        result = []
        for bucket in self._buckets.values():
            result.extend(bucket)
        return result

    # ── URL ──────────────────────────────────────────────────────────────────

    @property
    def base_url(self) -> str:
        return f"http://{self.host}/"

    @property
    def auth_url(self) -> str:
        return f"{self.base_url}u7.cgi?q0={quote(self.password, safe='')}"

    def _redact(self, text: Any) -> str:
        """Usuwa hasło z komunikatów (wyjątki aiohttp potrafią zawierać pełny URL)."""
        text = str(text)
        if self.password:
            text = text.replace(quote(self.password, safe=""), "***")
            text = text.replace(self.password, "***")
        return text

    # ── Sesja ────────────────────────────────────────────────────────────────

    async def _get_session(self) -> aiohttp.ClientSession:
        """Współdzielona sesja HA — NIE zamykać jej ręcznie (używana przez cały HA)."""
        return async_get_clientsession(self.hass)

    async def async_shutdown(self) -> None:
        self._writes.close()
        if self._reauth_task and not self._reauth_task.done():
            self._reauth_task.cancel()
        # Sesja jest współdzielona przez cały HA — NIE zamykamy jej tutaj.

    def start_reauth_task(self) -> None:
        """Uruchom proaktywny re-auth jeśli włączony."""
        if self._reauth_interval > 0:
            self._reauth_task = self.hass.async_create_background_task(
                self._proactive_reauth(),
                name=f"sterbox_reauth_{self.host}",
            )
            _LOGGER.info(
                "[%s] Proactive re-auth every %d min",
                self.host, self._reauth_interval
            )

    async def _proactive_reauth(self) -> None:
        """
        Co reauth_interval minut odświeża sesję zanim Sterbox ją zerwie.
        Pomija autoryzację jeśli hasło nie jest ustawione.

        Pojedyncza próba BEZ _auth_lock, żeby nie wstrzymywać cyklu odczytu.
        """
        while True:
            await asyncio.sleep(self._reauth_interval * 60)
            if not self.password:
                continue  # brak hasła = brak potrzeby re-auth
            _LOGGER.debug("[%s] Proactive re-auth", self.host)
            self._last_auth_reason = "proactive"
            if not await self._authenticate():
                _LOGGER.warning(
                    "[%s] Proactive re-auth failed — will retry on next read", self.host
                )
                self._authenticated = False
                # Ponowne logowanie wykona najbliższy odczyt.

    def _log_problem(self, msg: str, *args: Any) -> None:
        """Pierwszy błąd serii jako ostrzeżenie, kolejne tylko w DEBUG."""
        level = logging.WARNING if self._failing_since is None else logging.DEBUG
        _LOGGER.log(level, msg, *args)

    # ── Autentykacja ─────────────────────────────────────────────────────────

    @property
    def login_rejected(self) -> bool:
        """Kolejne logowania nie dają dostępu do danych — zwykle złe hasło."""
        return self._login_failures >= 2

    def _login_proven(self) -> None:
        if self.login_rejected:
            _LOGGER.info("[%s] Login works again", self.host)
        self._login_unproven = False
        self._login_failures = 0
        self._next_login     = 0.0

    def _login_failed(self) -> None:
        """Trzy próby w zwykłym rytmie, potem przerwy 2× dłuższe aż do LOGIN_RETRY_MAX."""
        self._login_unproven = False
        self._authenticated  = False
        self._login_failures += 1
        delay = min(LOGIN_RETRY_MAX, OFFLINE_RETRY_DELAY * 2 ** max(0, self._login_failures - 3))
        self._next_login = time.monotonic() + delay
        if self._login_failures == 2:
            _LOGGER.warning("[%s] No data after login — check the password", self.host)

    def _login_undecided(self) -> None:
        """Brak połączenia to nie złe hasło: po powrocie sterownika logujemy się od razu."""
        self._login_unproven = False
        self._login_failures = 0
        self._next_login     = 0.0

    async def _authenticate(self) -> bool:
        try:
            session = await self._get_session()
            async with session.get(self.auth_url, timeout=self._timeout) as resp:
                if resp.status == 200:
                    _LOGGER.debug("[%s] Auth OK", self.host)
                    self._authenticated  = True
                    self._last_auth_time   = datetime.now()
                    self._auth_count      += 1
                    self._login_unproven   = True
                    return True
                self._log_problem("[%s] Auth HTTP %s", self.host, resp.status)
                self._login_failed()
                return False
        except (aiohttp.ClientError, TimeoutError) as e:
            if self._is_dropped(e):
                self._login_failed()
            else:
                self._login_undecided()
            self._log_problem("[%s] Auth error: %s", self.host, self._redact(e) or type(e).__name__)
            return False

    @staticmethod
    def _is_dropped(err: Exception) -> bool:
        """Połączenie przyjęte i zamknięte bez odpowiedzi (tak wygląda też brak sesji)."""
        return (
            isinstance(err, (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError))
            and not isinstance(err, aiohttp.ClientConnectorError)
        )

    async def _ensure_authenticated(self, force: bool = False) -> bool:
        """force=True (polecenia): zaloguj się mimo przerwy po nieskutecznych próbach."""
        # Brak hasła = brak autoryzacji wymaganej
        if not self.password:
            self._authenticated = True
            return True
        if self._authenticated:
            return True
        async with self._auth_lock:
            if self._authenticated:
                return True
            if not force and time.monotonic() < self._next_login:
                return False
            # Jedna próba: kolejną wykona następny odczyt, więc awaria sterownika
            # nie blokuje ani cyklu odczytu, ani poleceń na wiele sekund.
            return await self._authenticate()

    async def _handle_auth_error(self, reason: str = "error_response") -> bool:
        self._authenticated    = False
        self._last_auth_reason = reason
        return await self._ensure_authenticated()

    # ── Zapytania ────────────────────────────────────────────────────────────

    def _build_read_query(self, variables: list[dict]) -> str:
        return "".join(f"@{v[VAR_CIRCUIT]}?{quote(v[VAR_QUERY], safe='')}&" for v in variables)

    def _parse_value(self, raw: str, circuit: str, varname: str) -> float | int | None:
        value = raw.strip()
        if value == "er":
            return None
        try:
            value = value.replace(",", ".")
            return int(float(value)) if circuit == CIRCUIT_GCD else float(value)
        except ValueError:
            _LOGGER.debug("[%s] Cannot parse '%s' for %s", self.host, value, varname)
            return None

    def _track_read(self, var: dict, raw: str, valid: bool) -> None:
        """Liczy kolejne błędne odczyty zmiennej („er”, puste pole, tekst zamiast liczby)."""
        name = var[VAR_NAME]
        key  = f"{var[VAR_CIRCUIT]}?{var[VAR_QUERY]}"
        if valid:
            self._error_counters[name] = 0
            if self.read_errors.pop(key, None) is not None:
                _LOGGER.info("[%s] @%s is readable again", self.host, key)
            return
        self._error_counters[name] = self._error_counters.get(name, 0) + 1
        if self._error_counters[name] < READ_ERROR_LIMIT:
            return
        if key not in self.read_errors:
            _LOGGER.warning("[%s] @%s returns '%s' — value removed",
                            self.host, key, raw.strip()[:40])
        self.read_errors[key] = "er" if raw.strip() == "er" else "invalid"

    def _drop_unreadable(self, data: dict[str, Any]) -> None:
        """Usuwa stare wartości zmiennych, których sterownik już nie podaje."""
        for bucket in self._buckets.values():
            for var in bucket:
                if f"{var[VAR_CIRCUIT]}?{var[VAR_QUERY]}" in self.read_errors:
                    for name in var.get("names", [var[VAR_NAME]]):
                        data.pop(name, None)

    @staticmethod
    def _split_values(text: str, count: int) -> list[str] | None:
        """
        Dzieli odpowiedź na wartości. Puste pole na początku lub końcu to brak
        wartości, a nie powód do przesunięcia pozostałych. None = nie da się
        jednoznacznie przypisać wartości do zmiennych.
        """
        values = text.strip().split("`")
        if len(values) == count + 2 and not values[0] and not values[-1]:
            return values[1:-1]
        if len(values) == count + 1 and bool(values[0]) != bool(values[-1]):
            return values[1:] if not values[0] else values[:-1]
        return values if len(values) == count else None

    def _parse_response(
        self, text: str, variables: list[dict], final: bool = True
    ) -> tuple[dict[str, Any], bool]:
        """
        Zwraca (wartości, czy to dane sterownika). Drugie False oznacza pustą lub
        obcą treść; przy final=False nastąpi ponowna próba, więc błędów nie liczymy.
        """
        values = self._split_values(text, len(variables))
        if values is None:
            values = text.strip("`").split("`")
            if final:
                # Nie wiadomo, która wartość jest czyja — cała paczka jest nieczytelna
                self._cycle_reads.extend((var, "", False) for var in variables)
            self._log_problem("[%s] Expected %d values, got %d",
                              self.host, len(variables), len(values))
            return {}, False
        result = {}
        for var, raw in zip(variables, values):
            parsed = self._parse_value(raw, var[VAR_CIRCUIT], var[VAR_NAME])
            if parsed is not None:
                for name in var.get("names", [var[VAR_NAME]]):
                    result[name] = parsed
        # „er” też jest odpowiedzią sterownika: zła nazwa zmiennej to nie brak
        # połączenia ani sesji
        understood = bool(result) or any(raw.strip() == "er" for raw in values)
        if understood or final:
            self._cycle_reads.extend(
                (var, raw, any(n in result for n in var.get("names", [var[VAR_NAME]])))
                for var, raw in zip(variables, values)
            )
        if understood:
            self._contact = True
            self._login_proven()
        return result, understood

    async def _fetch_batch(self, batch: list[dict], retry: bool = True) -> dict[str, Any]:
        if not await self._ensure_authenticated():
            self._link_down = True
            return {}
        url = self.base_url + self._build_read_query(batch)
        try:
            session = await self._get_session()
            async with session.get(url, timeout=self._timeout) as resp:
                if resp.status != 200:
                    self._log_problem("[%s] Read HTTP %s", self.host, resp.status)
                    if self._login_unproven:
                        self._login_failed()
                        self._link_down = True
                    elif retry:
                        if await self._handle_auth_error():
                            return await self._fetch_batch(batch, retry=False)
                        self._link_down = True
                    return {}
                text   = await resp.text(errors="replace")
                result, understood = self._parse_response(text, batch, final=not retry)
                if understood:
                    return result
                if self._login_unproven:
                    # Świeże logowanie nic nie dało, więc kolejne od razu też nie pomoże
                    self._login_failed()
                    self._link_down = True
                    return {}
                if retry:
                    if await self._handle_auth_error():
                        return await self._fetch_batch(batch, retry=False)
                    self._link_down = True
                return result
        except (aiohttp.ClientError, TimeoutError) as e:
            self._log_problem("[%s] Read error: %s", self.host, self._redact(e) or type(e).__name__)
            if not self._is_dropped(e):
                self._login_undecided()
            elif self._login_unproven:
                self._login_failed()
            # Sesja jest współdzielona — nie zamykamy, tylko resetujemy autoryzację.
            # Bez czekania i ponawiania tutaj: zrobi to następny cykl.
            self._authenticated = False
            self._last_auth_reason = "connection_error"
            self._link_down = True
            return {}

    async def _fetch_bucket(self, priority: str) -> dict[str, Any]:
        """Odpytuje wszystkie zmienne z danego bucketu (z podziałem na paczki po 35)."""
        vars_list = self._buckets.get(priority, [])
        if not vars_list:
            return {}
        combined: dict[str, Any] = {}
        batches = [
            vars_list[i:i + MAX_VARS_PER_REQUEST]
            for i in range(0, len(vars_list), MAX_VARS_PER_REQUEST)
        ]
        for i, batch in enumerate(batches):
            combined.update(await self._fetch_batch(batch))
            if self._link_down:
                break  # sterownik nie odpowiada — nie czekaj na timeout każdej paczki
            if i < len(batches) - 1 and self._rest_delay > 0:
                await asyncio.sleep(self._rest_delay)
        return combined

    # ── Główna metoda update ──────────────────────────────────────────────────

    async def _async_update_data(self) -> dict[str, Any]:
        """
        Wywoływana przez DataUpdateCoordinator co interval_high sekund.
        Sprawdza które buckety trzeba teraz odpytać na podstawie czasu.
        Zachowuje poprzednie dane — aktualizuje tylko to co odpytano.
        """
        now = time.monotonic()
        # Po awarii nie wracamy do starych wartości — wszystko czytamy od nowa
        combined: dict[str, Any] = {} if self._offline else dict(self.data or {})
        self._contact = self._link_down = False
        self._cycle_reads.clear()
        attempted: list[str] = []
        errors_before = dict(self.read_errors)

        for priority in (PRIORITY_HIGH, PRIORITY_MEDIUM, PRIORITY_LOW):
            if not self._buckets[priority]:
                continue
            # Powrót po awarii: pierwszy udany odczyt pociąga za sobą pozostałe
            if now < self._next_poll[priority] and not (self._offline and self._contact):
                continue
            attempted.append(priority)
            combined.update(await self._fetch_bucket(priority))
            self._next_poll[priority] = now + self._intervals[priority]
            if self._link_down:
                self._next_poll[priority] = now + min(
                    self._intervals[priority], OFFLINE_RETRY_DELAY)
                break

        if self._contact:
            self._consecutive_failures = 0
            self._failing_since = None
            self._offline = False
            # Błędy zmiennych liczymy tylko, gdy sterownik odpowiada; całkowity
            # brak odpowiedzi obsługuje próg niedostępności.
            for var, raw, valid in self._cycle_reads:
                self._track_read(var, raw, valid)
            self._drop_unreadable(combined)
            if self.read_errors != errors_before:
                # Panel pokazuje ⚠ także wtedy, gdy same wartości się nie zmieniły
                async_dispatcher_send(
                    self.hass, SIGNAL_LIVE_UPDATE, self.config_entry.entry_id)
            return combined

        if attempted:
            self._consecutive_failures += 1
            if self._failing_since is None:
                self._failing_since = now
            for priority in attempted:
                self._next_poll[priority] = now + (
                    OFFLINE_RETRY_DELAY if self._offline
                    else min(self._intervals[priority], OFFLINE_RETRY_DELAY)
                )

        if self._failing_since is not None:
            hint = " (no data after login, check the password)" if self.login_rejected else ""
            silence = time.monotonic() - self._failing_since
            if self._offline or silence >= self.offline_after:
                if not self._offline:
                    # Od teraz jeden wspólny rytm prób dla wszystkich priorytetów
                    self._offline = True
                    self._next_poll = dict.fromkeys(self._next_poll, now + OFFLINE_RETRY_DELAY)
                raise UpdateFailed(f"[{self.host}] No valid response for {silence:.0f} s{hint}")

        return combined

    # ── Zapis jednorazowy ─────────────────────────────────────────────────────

    def set_cover_motion(self, name: str, moving: str | None, last: str | None) -> None:
        """Ruch rolety dla panelu — liczony raz, w encji."""
        motion = {"moving": moving, "last": last}
        if self.cover_motion.get(name) != motion:
            self.cover_motion[name] = motion
            async_dispatcher_send(self.hass, SIGNAL_LIVE_UPDATE, self.config_entry.entry_id)

    def poll_interval(self, priority: str) -> int:
        """Co ile sekund odczytywane są zmienne o danym priorytecie."""
        return self._intervals.get(priority, self._intervals[PRIORITY_HIGH])

    @property
    def auth_stats(self) -> dict:
        """Statystyki autoryzacji dla panelu."""
        reason_labels = {
            "startup":          "Start integracji",
            "proactive":        "Proaktywny (zaplanowany)",
            "error_response":   "Błąd odpowiedzi Sterboxa",
            "connection_error": "Błąd połączenia",
            "session_expired":  "Wygaśnięcie sesji",
        }
        if not self.password:
            return {
                "last_auth_time":   None,
                "last_auth_reason": "Brak hasła — autoryzacja wyłączona",
                "auth_count":       0,
            }
        return {
            "last_auth_time":   self._last_auth_time.strftime("%H:%M:%S %d.%m") if self._last_auth_time else None,
            "last_auth_reason": reason_labels.get(self._last_auth_reason, self._last_auth_reason),
            "auth_count":       self._auth_count,
            "login_rejected":   self.login_rejected,
        }

    def _classify(self, circuit: str, query: str, value: Any) -> tuple[str, frozenset[str]]:
        """
        Rozpoznaje STOP i ruch rolety po zmiennej — tak samo dla encji rolety,
        przycisku i panelu. Roletę identyfikuje jej zmienna „góra”.
        """
        if circuit != CIRCUIT_SCD:
            return KIND_OTHER, frozenset()
        moves, moves_same, stops = set(), set(), set()
        for var in self._all_vars:
            if var.get(VAR_ENTITY_TYPE) != ENTITY_COVER:
                continue
            key = var.get(VAR_COVER_UP) or var.get(VAR_COVER_DOWN, "")
            for field, val_field in (
                (VAR_COVER_UP, VAR_COVER_VAL_UP), (VAR_COVER_DOWN, VAR_COVER_VAL_DOWN),
            ):
                if var.get(field) == query:
                    moves.add(key)
                    if int(var.get(val_field, 1)) == int(value):
                        moves_same.add(key)
            if var.get(VAR_COVER_STOP) == query and int(var.get(VAR_COVER_VAL_STOP, 1)) == int(value):
                stops.add(key)
        # Ta sama zmienna i wartość dla STOP i ruchu: bezpieczniej traktować jak ruch
        if stops and not moves_same:
            return KIND_STOP, frozenset(stops | moves)
        if moves:
            return KIND_MOVE, frozenset(moves)
        return KIND_OTHER, frozenset()

    async def async_write_value(self, circuit: str, query: str, value: Any) -> str:
        """Dodaje polecenie do kolejki sterownika i zwraca jego wynik (WRITE_*)."""
        kind, covers = self._classify(circuit, query, value)
        return await self._writes.submit(circuit, query, value, kind, covers)

    async def _send_command(self, cmd: Command, retry: bool = True) -> str:
        """Wysyła polecenie dokładnie raz (wywoływane przez kolejkę)."""
        limit = None if cmd.kind == KIND_STOP else WRITE_MAX_DELAY
        if cmd.deadline is not None:
            limit = min(WRITE_MAX_DELAY, cmd.deadline - self.hass.loop.time())
            if limit <= 0:
                return WRITE_EXPIRED
        try:
            async with asyncio.timeout(limit):
                if not await self._ensure_authenticated(force=True):
                    return WRITE_SUPERSEDED if cmd.superseded else WRITE_REJECTED
        except TimeoutError:
            return WRITE_SUPERSEDED if cmd.superseded else WRITE_EXPIRED
        if cmd.superseded:
            return WRITE_SUPERSEDED

        connect = WRITE_MAX_DELAY
        if cmd.deadline is not None:
            connect = min(connect, cmd.deadline - self.hass.loop.time())
            if connect <= 0:
                return WRITE_EXPIRED
        circuit, query, value = cmd.circuit, cmd.query, cmd.value
        formatted = str(value).replace(".", ",") if circuit == "sca" else str(int(value))
        url = f"{self.base_url}@{circuit}?{quote(query, safe='')}={formatted}&"
        cmd.sent = True
        try:
            session = await self._get_session()
            async with session.get(
                url, middlewares=(_no_resend,),
                timeout=aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT, connect=connect),
            ) as resp:
                if resp.status != 200:
                    return WRITE_REJECTED
                text = (await resp.text(errors="replace")).strip().strip("`")
        except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError) as e:
            _LOGGER.warning("[%s] Write error: %s", self.host, self._redact(e))
            self._authenticated = False
            return WRITE_REJECTED
        except _NoReplyError:
            text = ""  # połączenie zamknięte bez odpowiedzi, jak pusta strona
        except (aiohttp.ClientError, TimeoutError) as e:
            _LOGGER.warning(
                "[%s] No reply to @%s?%s=%s (%s) — not sent again",
                self.host, circuit, query, formatted, self._redact(e) or type(e).__name__,
            )
            self._authenticated = False
            return WRITE_UNCONFIRMED
        if text == "ok":
            self._login_proven()
            return WRITE_OK
        if text == "":
            # Bez sesji sterownik nie wykonuje polecenia i nie odpowiada. Tak samo
            # wygląda polecenie wykonane, ale bez odpowiedzi — rozstrzyga odczyt.
            expired = await self._session_expired(cmd)
            self._authenticated = False
            if expired and not retry:
                # Bez sesji mimo świeżego logowania: polecenie się nie wykonało
                self._login_failed()
                return WRITE_REJECTED
            if not expired:
                _LOGGER.warning("[%s] No reply to @%s?%s=%s — not sent again",
                                self.host, circuit, query, formatted)
                return WRITE_UNCONFIRMED
            _LOGGER.info("[%s] Session expired, sending @%s?%s=%s again after login",
                         self.host, circuit, query, formatted)
            self._last_auth_reason = "session_expired"
            cmd.sent = False
            return await self._send_command(cmd, retry=False)
        # „er” lub inna treść: sterownik odrzucił polecenie, logowanie tego nie zmieni
        return WRITE_REJECTED

    async def _session_expired(self, cmd: Command) -> bool:
        """
        Odczyt kontrolny tej samej zmiennej (niczego nie zmienia).
        True tylko wtedy, gdy sterownik przyjmuje połączenia, ale na odczyt też nie
        odpowiada. Wartość, „er”, timeout i brak połączenia dają False.
        """
        if not self.password:
            return False
        limit = WRITE_MAX_DELAY
        if cmd.deadline is not None:
            limit = min(limit, cmd.deadline - self.hass.loop.time())
            if limit <= 0:
                return False
        circuit = CIRCUIT_GCD if cmd.circuit == CIRCUIT_SCD else CIRCUIT_GCA
        session = await self._get_session()
        return PROBE_NO_SESSION == await async_probe_session(
            session, self.host, circuit, cmd.query, limit)

    async def async_write_or_raise(self, circuit: str, query: str, value: Any) -> bool:
        """
        Zapis z encji — przy niepowodzeniu UI pokazuje komunikat błędu.
        False = polecenie zastąpione nowszym, nic nie zostało wysłane.
        """
        result = await self.async_write_value(circuit, query, value)
        if result == WRITE_SUPERSEDED:
            return False
        if result != WRITE_OK:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key={
                    WRITE_UNCONFIRMED: "write_unconfirmed", WRITE_EXPIRED: "write_expired",
                }.get(result, "write_failed"),
                translation_placeholders={
                    "host": self.host,
                    "command": f"@{circuit}?{query}={value}",
                },
            )
        return True

    # ── Test połączenia ───────────────────────────────────────────────────────

    async def async_test_connection(self) -> dict[str, Any]:
        """
        Testuje połączenie ze Sterboxem.
        Zwraca: {ok, auth_ok, read_ok, response_ms, error}
        """
        result: dict[str, Any] = {
            "ok": False, "auth_ok": False,
            "read_ok": False, "response_ms": None, "error": None,
        }
        # Test połączenia
        t0 = time.monotonic()
        try:
            session = await self._get_session()
            async with session.get(self.base_url, timeout=self._timeout) as resp:
                result["response_ms"] = round((time.monotonic() - t0) * 1000)
                if resp.status != 200:
                    result["error"] = f"HTTP {resp.status}"
                    return result
        except (aiohttp.ClientError, TimeoutError) as e:
            # Bez sesji sterownik może zamknąć połączenie; rozstrzygnie logowanie
            if not (self.password and self._is_dropped(e)):
                result["error"] = self._redact(e) or type(e).__name__
                return result

        # Test autoryzacji
        self._authenticated = False
        result["auth_ok"] = await self._authenticate()
        if not result["auth_ok"]:
            result["error"] = "Autoryzacja nieudana"
            return result

        # Test odczytu — pierwsze zmienne z high bucket
        sample = (self._buckets.get(PRIORITY_HIGH) or self.read_vars)[:1]
        if sample:
            t1 = time.monotonic()
            read_result = await self._fetch_batch(sample, retry=False)
            if self.password and not self._authenticated:
                result["auth_ok"] = False
                result["error"]   = "Brak danych po zalogowaniu — sprawdź hasło"
            result["read_ms"]  = round((time.monotonic() - t1) * 1000)
            result["read_ok"]  = bool(read_result)
            result["read_val"] = str(read_result) if read_result else "brak danych"
        else:
            result["read_ok"]  = True
            result["read_val"] = "brak zmiennych odczytu"

        result["ok"] = result["auth_ok"] and result["read_ok"]
        return result


type SterboxConfigEntry = ConfigEntry[SterboxCoordinator]
