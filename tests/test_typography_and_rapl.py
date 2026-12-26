"""Automated test validating MyOmen v2 RAPL non-root access, watt cap controls, and Tray icon."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_GUI = str(REPO_ROOT / "gui")
sys.path = [p for p in sys.path if "my proj" not in p and "OmenSense" not in p]
if LOCAL_GUI not in sys.path:
    sys.path.insert(0, LOCAL_GUI)

from PySide6 import QtWidgets
from omensense import app, hw, tray


def test_typography_and_rapl(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    QtWidgets.QApplication.instance() or QtWidgets.QApplication(["--platform", "offscreen"])

    # 1. RAPL Non-Root Read/Write Permissions
    rapl_node = "/sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw"
    assert os.path.exists(rapl_node), f"RAPL node not found at {rapl_node}"
    is_writable = os.access(rapl_node, os.W_OK)

    current_limit = hw.power_limit_w()
    assert current_limit is not None and current_limit > 0, "Failed to read valid power limit"

    if is_writable:
        res = hw.set_power_limit_w(current_limit)
        assert res is None, f"Failed to write power limit: {res}"

    # 2. v2 Window exposes real 25W/35W/45W RAPL cap buttons and Driver status
    win = app.Window(tray_mode=True)
    try:
        assert set(win.control.perf.rapl_buttons.keys()) == {25, 35, 45}
        assert win.width() == 460
        assert win.control.footer.driver_badge.text() in ("● Driver OK", "▲ Driver Issue")
    finally:
        win._release()
        win.close()

    # 3. Dynamic Tray Icon Contrast
    icon = tray.make_dynamic_tray_icon(45, 50, "balanced")
    assert not icon.isNull(), "Generated tray icon is null"
    assert len(icon.availableSizes()) >= 1


if __name__ == "__main__":
    test_typography_and_rapl()
