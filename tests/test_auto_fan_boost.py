"""Auto Fan heat protection: Max on sustained heat only, bounded so fans cannot stay stuck on Max."""
from __future__ import annotations

import os
import pathlib
import sys
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "gui"))

from PySide6 import QtWidgets
from omensense import app, config, hw
from omensense.smart import AutoFanBoost


def _ensure_qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def run(boost: AutoFanBoost, temp: float | None, start: float, seconds: int) -> list[bool]:
    return [boost.step(temp, start + i) for i in range(seconds)]


def test_short_spike_does_not_start_the_fans():
    b = AutoFanBoost()
    assert not any(run(b, 98, 1000, 9))
    assert not any(run(b, 80, 1009, 5))


def test_sustained_heat_starts_then_cooling_returns_to_auto():
    b = AutoFanBoost()
    assert run(b, 96, 1000, 12)[-1] is True
    assert run(b, 90, 1012, 10)[-1] is True
    assert run(b, 80, 1022, 17)[-1] is False


def test_never_stuck_even_if_it_stays_hot():
    b = AutoFanBoost()
    states = run(b, 97, 1000, 600)
    longest = max(len(s) for s in "".join("1" if x else "0" for x in states).split("0"))
    assert 0 < longest <= AutoFanBoost.MAX_RUN_S


def test_missing_sensor_releases_the_fans():
    b = AutoFanBoost()
    run(b, 97, 1000, 12)
    assert b.step(None, 1012) is False


def test_window_persists_fan_mode_and_releases_stuck_max(tmp_path, monkeypatch):
    _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    writes: list[bool] = []
    current = {"max": True}

    def set_max(on: bool):
        writes.append(on)
        current["max"] = on
        return None

    with mock.patch.object(hw, "max_fan", side_effect=lambda: current["max"]), \
         mock.patch.object(hw, "set_max_fan", side_effect=set_max):
        win = app.Window(tray_mode=True)
        try:
            if win.worker:
                win.worker.stop()
            # Default fan_mode is "auto": startup clears a leftover Max Fan
            assert win._fan_mode == "auto"
            assert win.governor.auto_fan_locked is True
            assert current["max"] is False

            # Explicit Max Fan is saved and re-asserted if EC watchdog drops it
            win.on_fan_mode("max")
            assert config.load_state()["fan_mode"] == "max"
            assert win.governor.auto_fan_locked is False
            current["max"] = False
            win.on_telemetry_updated({"sensors": {"cpu_temp": 70.0}, "gpu": {}, "max_fan": False})
            assert current["max"] is True

            # Switching back to Auto saves "auto" and locks governor fan override
            win.on_fan_mode("auto")
            assert config.load_state()["fan_mode"] == "auto"
            assert win.governor.auto_fan_locked is True
            assert current["max"] is False
        finally:
            win._release()
            win.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and name != "test_window_persists_fan_mode_and_releases_stuck_max":
            fn()
    print("ok")
