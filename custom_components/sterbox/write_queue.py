"""
Kolejka poleceń jednego sterownika.

- Polecenia wychodzą pojedynczo.
- STOP idzie na początek i kasuje czekające ruchy tej samej rolety.
- Nowy ruch rolety zastępuje jej starszy, jeszcze niewysłany.
- Ruchy rolet i pozostałe polecenia wychodzą na zmianę.
- Polecenie niewysłane w WRITE_MAX_DELAY przepada. Czas zajęty przez sprawnie
  wykonywane polecenia się nie liczy. STOP nie przepada: spóźniony jest nieszkodliwy.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .const import WRITE_MAX_DELAY

_LOGGER = logging.getLogger(__name__)

# Wynik zapisu
WRITE_OK          = "ok"
WRITE_REJECTED    = "rejected"     # sterownik nie przyjął polecenia albo go nie dostał
WRITE_UNCONFIRMED = "unconfirmed"  # polecenie wysłane, brak odpowiedzi — mogło się wykonać
WRITE_EXPIRED     = "expired"      # nie udało się wysłać na czas, polecenie anulowane
WRITE_SUPERSEDED  = "superseded"   # zastąpione przez STOP lub nowszy ruch tej rolety

KIND_STOP  = "stop"
KIND_MOVE  = "move"
KIND_OTHER = "other"


@dataclass(eq=False)
class Command:
    """Jedno polecenie zapisu."""

    circuit: str
    query: str
    value: Any
    kind: str
    covers: frozenset[str]            # rolety, których dotyczy (dla STOP i ruchu)
    future: asyncio.Future[str]
    queued_at: float
    deadline: float | None            # None = bez limitu (STOP)
    sent: bool = False
    superseded: bool = False
    timer: asyncio.TimerHandle | None = field(default=None, repr=False)

    def resolve(self, result: str) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if not self.future.done():
            self.future.set_result(result)


class WriteQueue:
    """Kolejka z jednym zadaniem wysyłającym, uruchamianym tylko gdy jest co wysłać."""

    def __init__(
        self, hass: HomeAssistant, name: str, send: Callable[[Command], Awaitable[str]]
    ) -> None:
        self._hass = hass
        self._name = name
        self._send = send
        self._stops:  deque[Command] = deque()
        self._moves:  deque[Command] = deque()
        self._others: deque[Command] = deque()
        self._current: Command | None = None
        self._last_kind = KIND_OTHER
        self._worker: asyncio.Task | None = None
        self._closed = False

    @property
    def pending(self) -> int:
        return len(self._stops) + len(self._moves) + len(self._others)

    async def submit(
        self, circuit: str, query: str, value: Any, kind: str, covers: frozenset[str]
    ) -> str:
        """Dodaje polecenie i czeka na wynik."""
        if self._closed:
            return WRITE_REJECTED
        loop = self._hass.loop
        now  = loop.time()
        cmd  = Command(
            circuit, query, value, kind, covers, loop.create_future(), now,
            None if kind == KIND_STOP else now + WRITE_MAX_DELAY,
        )
        if kind in (KIND_STOP, KIND_MOVE):
            self._supersede_moves(covers)
        self._queue_for(kind).append(cmd)
        self._arm(cmd)
        if self._worker is None or self._worker.done():
            self._worker = self._hass.async_create_background_task(
                self._run(), f"sterbox_write_{self._name}")
        return await cmd.future

    def close(self) -> None:
        """Wyłączenie integracji: nic więcej nie zostanie wysłane."""
        self._closed = True
        if self._worker and not self._worker.done():
            self._worker.cancel()
        self._drop_all()

    # ── Wewnętrzne ────────────────────────────────────────────────────────────

    def _queue_for(self, kind: str) -> deque[Command]:
        return {KIND_STOP: self._stops, KIND_MOVE: self._moves}.get(kind, self._others)

    def _supersede_moves(self, covers: frozenset[str]) -> None:
        for cmd in [c for c in self._moves if c.covers & covers]:
            self._moves.remove(cmd)
            cmd.resolve(WRITE_SUPERSEDED)
        # Bieżący ruch też tracimy, jeśli czeka na zalogowanie albo miałby być
        # wysłany ponownie. Na już wysłane polecenie to nie wpływa.
        cur = self._current
        if cur and cur.kind == KIND_MOVE and cur.covers & covers:
            cur.superseded = True

    def _arm(self, cmd: Command) -> None:
        if cmd.timer:
            cmd.timer.cancel()
        if cmd.deadline is not None:
            cmd.timer = self._hass.loop.call_at(cmd.deadline, self._expire, cmd)

    def _expire(self, cmd: Command) -> None:
        queue = self._queue_for(cmd.kind)
        if cmd in queue:
            queue.remove(cmd)
            cmd.resolve(WRITE_EXPIRED)

    def _next(self) -> Command | None:
        if self._stops:
            return self._stops.popleft()
        first, second = (
            (self._others, self._moves) if self._last_kind == KIND_MOVE
            else (self._moves, self._others)
        )
        for queue in (first, second):
            if queue:
                cmd = queue.popleft()
                self._last_kind = cmd.kind
                return cmd
        return None

    async def _run(self) -> None:
        loop = self._hass.loop
        try:
            while (cmd := self._next()) is not None:
                if cmd.timer:
                    cmd.timer.cancel()
                    cmd.timer = None
                if cmd.future.done():
                    continue  # wywołanie przerwane w HA
                self._current = cmd
                started = loop.time()
                result  = WRITE_REJECTED
                try:
                    result = await self._send(cmd)
                except asyncio.CancelledError:
                    result = WRITE_UNCONFIRMED if cmd.sent else WRITE_REJECTED
                    raise
                except Exception:
                    # Jedno wadliwe polecenie nie może zatrzymać kolejnych (np. STOP)
                    _LOGGER.exception("[%s] Unexpected error while sending", self._name)
                    if cmd.sent:
                        result = WRITE_UNCONFIRMED
                finally:
                    self._current = None
                    cmd.resolve(result)
                self._extend_deadlines(started, loop.time())
        finally:
            if self._hass.is_stopping or self._closed:
                self._drop_all()

    def _extend_deadlines(self, started: float, finished: float) -> None:
        """Czekanie na sprawnie wykonane polecenie nie skraca czasu pozostałym."""
        if finished - started >= WRITE_MAX_DELAY:
            return  # sterownik się zawiesił — czekające polecenia mają przepaść
        for cmd in (*self._moves, *self._others):
            cmd.deadline += finished - max(started, cmd.queued_at)
            self._arm(cmd)

    def _drop_all(self) -> None:
        for queue in (self._stops, self._moves, self._others):
            while queue:
                queue.popleft().resolve(WRITE_REJECTED)
