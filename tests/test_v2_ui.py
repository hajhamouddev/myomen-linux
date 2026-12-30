"""MyOmen v2 unit tests: single-window layout, RAPL watt cap, TelemetryWorker pause, tray state-gating."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_GUI = str(REPO_ROOT / "gui")
if LOCAL_GUI not in sys.path:
    sys.path.insert(0, LOCAL_GUI)

from PySide6 import QtWidgets
from omensense import app, config, hw, telemetry, tray


def _ensure_qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_v2_window_geometry_and_four_cards(tmp_path, monkeypatch):
    _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    win = app.Window(tray_mode=True)
    try:
        assert win.width() == 460
        assert win.height() == 680
        assert win.control.vitals is not None
        assert win.control.perf is not None
        assert win.control.keyboard is not None
        assert win.control.footer is not None
        assert set(win.control.perf.rapl_buttons.keys()) == {25, 35, 45}
        assert len(win.control.keyboard.preset_buttons) == 5
        assert win.control.keyboard.zones_container.isHidden()
        win.control.keyboard.zones_toggle.click()
        assert not win.control.keyboard.zones_container.isHidden()
    finally:
        win._release()
        win.close()


def test_v2_rapl_watt_cap_applies_and_persists(tmp_path, monkeypatch):
    _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    written: list[tuple[int, int]] = []

    with mock.patch.object(hw, "set_power_limits_w", side_effect=lambda p1, p2: written.append((p1, p2)) or None), \
         mock.patch.object(hw, "power_limit_w", side_effect=lambda: written[-1][0] if written else 45):
        win = app.Window(tray_mode=True)
        try:
            win.on_rapl_cap(35)
            assert written[-1] == (35, 45)
            assert win.governor.ceiling == (35, 45)
            saved = config.load_state()
            assert saved["cpu"]["pl1_w"] == 35
            assert saved["cpu"]["pl2_w"] == 45
            assert win.control.perf.rapl_readout.text() == "35W"
        finally:
            win._release()
            win.close()


def test_v2_tray_state_gating_no_redundant_icon_updates():
    _ensure_qapp()
    dummy = QtWidgets.QWidget()
    t = tray.Tray(dummy)
    with mock.patch.object(t, "setIcon", wraps=t.setIcon) as mock_icon, \
         mock.patch.object(t, "setToolTip", wraps=t.setToolTip) as mock_tip:
        snap = {"cpu_temp": 55, "fans": [2000, 2200]}
        gpu_d = {"temp": 45}
        t.refresh(snap, gpu_d, "balanced", wattage=15.0, max_fan=False)
        t.refresh(snap, gpu_d, "balanced", wattage=15.0, max_fan=False)
        t.refresh(snap, gpu_d, "balanced", wattage=15.0, max_fan=False)
        # Same profile + same temp bucket -> icon & tooltip set exactly once
        assert mock_icon.call_count == 1
        assert mock_tip.call_count == 1
        # Crossing into warm bucket (>=72C) triggers one new icon update
        t.refresh({"cpu_temp": 78, "fans": [2600, 2800]}, gpu_d, "balanced", wattage=28.0, max_fan=False)
        assert mock_icon.call_count == 2


def test_v2_telemetry_worker_pauses_when_hidden():
    _ensure_qapp()
    w = telemetry.TelemetryWorker(visible=False, guard_active=False)
    assert w._user_mode == "tray"
    assert w._guard_active is False
    w.set_ui_state(True)
    assert w._user_mode == "active"
    w.set_ui_state(False)
    assert w._user_mode == "tray"


def test_v2_watt_cap_survives_a_power_mode_switch_and_resume(tmp_path, monkeypatch):
    """The firmware writes its own CPU limits on every mode switch; the cap picked by hand must win."""
    qapp = _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config.save_state({"active_profile": "balanced", "cpu": {"pl1_w": 25, "pl2_w": 35}})
    limits = {"now": (25, 35)}

    def firmware_switch(_mode):
        limits["now"] = (90, 107)

    def write(pl1, pl2):
        limits["now"] = (pl1, pl2)

    with mock.patch.object(hw, "set_platform_profile", side_effect=firmware_switch), \
         mock.patch.object(hw, "profile", return_value="balanced"), \
         mock.patch.object(hw, "power_limits_w", side_effect=lambda: limits["now"]), \
         mock.patch.object(hw, "power_limit_w", side_effect=lambda: limits["now"][0]), \
         mock.patch.object(hw, "set_power_limits_w", side_effect=write):
        win = app.Window(tray_mode=True)
        try:
            win.on_power_profile_selected("performance")
            assert limits["now"] == (25, 35)

            limits["now"] = (90, 107)   # the firmware's late write, after the switch returned
            deadline = time.monotonic() + 3
            while limits["now"] != (25, 35) and time.monotonic() < deadline:
                qapp.processEvents()
                time.sleep(0.01)
            assert limits["now"] == (25, 35)

            win.on_system_resumed()
            assert limits["now"] == (25, 35)

            limits["now"] = (15, 25)   # Thermal Guard holds a lower limit: leave it alone
            win._enforce_watt_cap()
            assert limits["now"] == (15, 25)

            win.on_power_profile_selected("max")   # Max is meant to raise the limit
            assert limits["now"] == (90, 107)
            assert not win._cap_recheck.isActive()   # no late check left over from the switch before it
        finally:
            win._release()
            win.close()
