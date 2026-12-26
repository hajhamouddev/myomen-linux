"""Background telemetry worker for MyOmen v2.

Polls sysfs sensors, coretemp hot-core, RAPL wattage, GPU (D3cold-safe), and
power source on a dedicated QThread:
- Window visible: polls every 2000 ms.
- Window hidden + Thermal Guard OFF: paused completely (0% idle CPU).
- Window hidden + Thermal Guard ON: lightweight thermal-only poll every 5000 ms
  (15000 ms on battery) so overheat protection stays active at <0.1% CPU.
"""

from __future__ import annotations

import glob
import os
import time

from PySide6 import QtCore

from . import gpu, hw

POLL_VISIBLE_MS = 2000
POLL_GUARD_AC_MS = 5000
POLL_GUARD_BAT_MS = 15000


def read_cpu_temps() -> tuple[int | None, int | None]:
    """Return (package_temp_c, hottest_core_temp_c) from coretemp hwmon."""
    core_node = hw.find_hwmon_by_name("coretemp")
    if core_node is None:
        return None, None
    pkg_raw = hw._num(str(core_node / "temp1_input"))
    pkg = pkg_raw // 1000 if pkg_raw is not None else None

    core_temps: list[int] = []
    for path in sorted(glob.glob(str(core_node / "temp*_input"))):
        if os.path.basename(path) == "temp1_input":
            continue
        val = hw._num(path)
        if val is not None:
            core_temps.append(val // 1000)

    hot_core = max(core_temps) if core_temps else pkg
    return pkg, hot_core


class TelemetryWorker(QtCore.QThread):
    """Low-overhead QThread polling hardware telemetry with pause-when-hidden."""

    telemetry_updated = QtCore.Signal(dict)

    def __init__(self, parent: QtCore.QObject | None = None,
                 visible: bool = False, guard_active: bool = False):
        super().__init__(parent)
        self._running = True
        self._user_mode = "active" if visible else "tray"
        self._guard_active = bool(guard_active)
        self._mutex = QtCore.QMutex()
        self._cond = QtCore.QWaitCondition()
        self._rapl = hw.RaplMonitor()

    def set_ui_state(self, visible: bool) -> None:
        with QtCore.QMutexLocker(self._mutex):
            self._user_mode = "active" if visible else "tray"
            self._cond.wakeOne()

    def set_guard_active(self, active: bool) -> None:
        with QtCore.QMutexLocker(self._mutex):
            self._guard_active = bool(active)
            self._cond.wakeOne()

    def trigger_poll(self) -> None:
        with QtCore.QMutexLocker(self._mutex):
            self._cond.wakeOne()

    def stop(self) -> None:
        with QtCore.QMutexLocker(self._mutex):
            self._running = False
            self._cond.wakeOne()
        self.wait(2000)

    def _collect(self, full: bool) -> dict:
        sensors_data = hw.sensors()
        pkg, hot_core = read_cpu_temps()
        if pkg is not None:
            sensors_data["cpu_temp"] = pkg
        sensors_data["hot_core_temp"] = hot_core

        gpu_data = gpu.read(sync=False) or {}
        power_src = hw.power_source()
        prof = hw.profile()
        max_f = hw.max_fan()

        if full:
            wattage = self._rapl.sample()
            limits = hw.power_limits_w()
            limit_w = limits[0] if limits else hw.power_limit_w()
        else:
            wattage = None
            limits = None
            limit_w = hw.power_limit_w()

        return {
            "timestamp": time.time(),
            "sensors": sensors_data,
            "gpu": gpu_data,
            "wattage": wattage,
            "power_limit_w": limit_w,
            "power_limits_w": limits,
            "power_source": power_src,
            "profile": prof,
            "max_fan": max_f,
        }

    def run(self) -> None:
        # Take one initial snapshot on startup so tray/UI have live data immediately
        try:
            self.telemetry_updated.emit(self._collect(full=True))
        except Exception:
            pass

        while True:
            with QtCore.QMutexLocker(self._mutex):
                if not self._running:
                    break
                visible = (self._user_mode == "active")
                guard = self._guard_active

                if not visible and not guard:
                    # Window hidden and Thermal Guard off -> sleep indefinitely (0% CPU)
                    self._cond.wait(self._mutex)
                    continue

            try:
                snapshot = self._collect(full=visible)
                self.telemetry_updated.emit(snapshot)
                ps = snapshot.get("power_source") or {}
                on_battery = (ps.get("on_ac") is False)
                if visible:
                    sleep_ms = POLL_VISIBLE_MS
                elif on_battery:
                    sleep_ms = POLL_GUARD_BAT_MS
                else:
                    sleep_ms = POLL_GUARD_AC_MS
            except Exception:
                sleep_ms = POLL_GUARD_AC_MS

            with QtCore.QMutexLocker(self._mutex):
                if not self._running:
                    break
                self._cond.wait(self._mutex, sleep_ms)
