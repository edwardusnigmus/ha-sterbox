"""Wspólna konfiguracja testów."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

_pkg = types.ModuleType("custom_components")
_pkg.__path__ = [str(ROOT / "custom_components")]
sys.modules["custom_components"] = _pkg


@pytest.fixture(autouse=True)
def _integration(enable_custom_integrations, socket_enabled):
    yield


@pytest.fixture(autouse=True)
def mock_bluetooth_adapters():
    """Bluetooth nie jest tu potrzebny."""
    yield


@pytest.fixture(autouse=True)
def fast_offline(monkeypatch):
    """Krótsze czasy: 3 s zamiast 30 s, próba co 1 s zamiast 5 s."""
    from custom_components.sterbox import coordinator
    monkeypatch.setattr(coordinator, "OFFLINE_AFTER", 3)
    monkeypatch.setattr(coordinator, "OFFLINE_RETRY_DELAY", 1)
    monkeypatch.setattr(coordinator, "DEFAULT_TIMEOUT", 1)


@pytest.fixture
async def sim():
    from helpers import BASE
    from sim import Sim
    simulator = await Sim(BASE).start()
    yield simulator
    await simulator.stop()
