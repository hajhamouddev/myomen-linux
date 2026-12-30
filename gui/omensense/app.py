"""MyOmen v2 entrypoint — G-Helper-style single-window control center.

Preserves single-instance Unix socket (`InstanceServer`), `--tray` mode,
systemd sleep/wake hardware recovery (`SleepMonitor`), Thermal Guard
(`smart.BabySmartGovernor`), and strict keyboard-OFF persistence across
restarts and sleep/wake cycles.
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import socket
import sys
import tempfile
import time
from pathlib import Path

LOCAL_GUI = str(Path(__file__).resolve().parent.parent)
sys.path = [p for p in sys.path if "my proj" not in p and "OmenSense" not in p]
if LOCAL_GUI not in sys.path:
    sys.path.insert(0, LOCAL_GUI)

from PySide6 import QtCore, QtGui, QtWidgets

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = "omensense"

from . import audio, config, effects, hardware, hw, smart, state, telemetry, ui
from .tray import Tray


def _saved_keyboard_is_off() -> bool:
    """True if profiles.json explicitly saved all 4 zones at brightness 0."""
    saved = state.last_lighting()
    if not saved:
        return False
    return all(
        isinstance(saved.get(z), dict) and int(saved[z].get("brightness", 0)) == 0
        for z in hw.ZONES
    )


class Window(QtWidgets.QMainWindow):
    """Main MyOmen v2 control center window (460x680 px)."""

    def __init__(self, tray_mode: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("MyOmen")
        self.setFixedWidth(460)
        self.resize(460, 680)
        self.setStyleSheet(ui.STYLESHEET)

        self.tray_mode = tray_mode
        self.server: InstanceServer | None = None
        self._quitting = False
        self._kb_off_locked = False
        self._fan_mode: str = "auto"
        self._last_snapshot: dict = {}
        self._cap_recheck = QtCore.QTimer(self, singleShot=True, interval=450)
        self._cap_recheck.timeout.connect(self._enforce_watt_cap)

        # Core engines
        self.governor = smart.BabySmartGovernor()
        self.auto_boost = smart.AutoFanBoost()
        self.audio_engine = audio.PresetEngine()
        self.control = ui.ControlCenter()
        self.setCentralWidget(self.control)

        # Compatibility handles for existing test suites
        self.home = self
        self.power_platform_card = self.control.perf

        # Wire UI signals
        self.control.hide_requested.connect(self.hide)
        self.control.perf.profile_requested.connect(self._on_ui_profile_click)
        self.control.perf.fan_mode_requested.connect(self.on_fan_mode)
        self.control.perf.rapl_cap_requested.connect(self.on_rapl_cap)
        self.control.perf.guard_toggled.connect(self.on_guard_toggled)

        self.control.keyboard.power_toggled.connect(self.on_keyboard_power)
        self.control.keyboard.brightness_changed.connect(self.on_keyboard_brightness)
        self.control.keyboard.preset_selected.connect(self.on_keyboard_preset)
        self.control.keyboard.zone_color_picked.connect(self.on_zone_color_picked)

        self.control.footer.autostart_toggled.connect(self.on_autostart_toggled)
        self.control.footer.limiter_toggled.connect(self.on_limiter_toggled)

        # System tray
        self.tray: Tray | None = None
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable() or tray_mode:
            self.tray = Tray(self)
            self.tray.show()

        # Restore persisted hardware state safely (NEVER turn keyboard ON if saved OFF)
        self._restore_initial_state()

        # Sleep/wake monitor
        self.sleep_monitor = hardware.SleepMonitor(self)
        self.sleep_monitor.prepare_for_sleep.connect(self._on_prepare_for_sleep)
        self.sleep_monitor.resumed.connect(self._schedule_resume_recovery)

        # Background telemetry thread (2s when visible, paused when hidden & guard off)
        self.worker = telemetry.TelemetryWorker(
            self, visible=not tray_mode, guard_active=True  # heat protection also runs in the tray
        )
        self.worker.telemetry_updated.connect(self.on_telemetry_updated)
        self.worker.start()

    # ------------------------------------------------------------ State Restore

    def _restore_initial_state(self) -> None:
        persisted = config.load_state()

        # 1. Keyboard OFF persistence: if saved OFF, enforce OFF and lock
        if _saved_keyboard_is_off() or state.keyboard_is_off():
            self._kb_off_locked = True
            state.keyboard_off()
        self._sync_keyboard_ui()

        # 2. Saved CPU RAPL cap
        cpu_cfg = persisted.get("cpu") or {}
        pl1 = cpu_cfg.get("pl1_w")
        pl2 = cpu_cfg.get("pl2_w")
        if isinstance(pl1, int) and pl1 in ui.RAPL_TIERS:
            hw.set_power_limits_w(pl1, int(pl2) if isinstance(pl2, int) else ui.RAPL_TIERS[pl1][1])
            self.governor.ceiling = (pl1, int(pl2) if isinstance(pl2, int) else ui.RAPL_TIERS[pl1][1])

        # 2b. Persisted Fan Mode (default "auto" -> AutoFanBoost owns heat protection)
        saved_fan = persisted.get("fan_mode")
        if saved_fan not in ("auto", "max"):
            saved_fan = "auto"
        self._fan_mode = saved_fan
        self.governor.auto_fan_locked = (saved_fan == "auto")
        if saved_fan == "auto" and hw.max_fan() is True:
            hw.set_max_fan(False)
        elif saved_fan == "max" and hw.max_fan() is False:
            hw.set_max_fan(True)

        # 3. Thermal Guard (BabySmartGovernor)
        gov_cfg = persisted.get("governor") or {}
        if gov_cfg.get("baby_smart"):
            err = self.governor.start(time.monotonic())
            if err:
                self._status(err)
        self.control.perf.set_guard_state(self.governor.enabled)

        # 4. Power profile, fan, RAPL, footer status
        self.control.perf.set_active_profile(hw.profile())
        self.control.perf.set_fan_state(hw.max_fan())
        self.control.perf.set_rapl_limit(hw.power_limit_w())
        self.control.footer.set_autostart(state.autostart_enabled())
        self.control.footer.set_limiter(bool(self.audio_engine.current))
        problems = hw.driver_problems()
        self.control.footer.set_driver_status(hw.driver_present() and not problems, problems)

    def _enforce_watt_cap(self) -> None:
        """Lower the CPU limits to the cap picked by hand. Never raises them: Thermal Guard may hold them lower."""
        cap = self.governor.ceiling
        limits = hw.power_limits_w()
        if not cap or not limits or (limits[0] <= cap[0] and limits[1] <= cap[1]):
            return
        err = hw.set_power_limits_w(min(limits[0], cap[0]), min(limits[1], cap[1]))
        if err:
            self._status(err)
        self.control.perf.set_rapl_limit(hw.power_limit_w())

    def _keep_watt_cap(self) -> None:
        """A power mode switch makes the firmware write its own limits, partly after the switch returns."""
        self._enforce_watt_cap()
        self._cap_recheck.start()

    def _status(self, text: str) -> None:
        self.control.status_msg.setText(text[:48])

    # -------------------------------------------------------- Performance & Fan

    def _on_ui_profile_click(self, mode: str) -> None:
        if mode == "quiet":
            # Owner rule: firmware profile stays Balanced; Quiet applies 25W cap + Auto fan
            self.on_power_profile_selected("balanced")
            self.on_rapl_cap(25)
            self.on_fan_mode("auto")
            self.control.perf.set_active_profile("quiet")
            self._status("Quiet (Balanced + 25W)")
            return
        self.on_power_profile_selected(mode)

    def on_power_profile_selected(self, mode: str) -> None:
        """Canonical profile switcher synchronized across hardware, UI, config, and tray."""
        canonical = "balanced" if mode in ("quiet", "low-power") else mode
        err = hw.set_platform_profile(canonical)
        if err:
            self._status(err)
            return
        if canonical == "max":   # Max is meant to raise the limit
            self._cap_recheck.stop()
            self._save_fan_mode("max")
            self.governor.auto_fan_locked = False
        else:
            if self._fan_mode == "max":
                self._save_fan_mode("auto")
                self.governor.auto_fan_locked = True
            self._keep_watt_cap()
        actual = hw.profile() or canonical
        config.save_active_profile(actual)
        self.governor.sync_profile(actual)
        self.control.perf.set_active_profile(actual)
        self.control.perf.set_fan_state(hw.max_fan())
        self.control.perf.set_rapl_limit(hw.power_limit_w())
        if self.tray:
            self.tray.refresh(
                self._last_snapshot.get("sensors") or {},
                self._last_snapshot.get("gpu") or {},
                actual,
                wattage=self._last_snapshot.get("wattage"),
                max_fan=hw.max_fan(),
                limit_w=hw.power_limit_w(),
                guard_enabled=self.governor.enabled,
            )
        self._status(f"Profile: {hw.PROFILE_TITLES.get(actual, actual)}")

    def _save_fan_mode(self, mode: str) -> None:
        self._fan_mode = mode
        doc = config.load_state()
        doc["fan_mode"] = mode
        config.save_state(doc)

    def on_fan_mode(self, mode: str) -> None:
        is_max = (mode == "max")
        err = hw.set_max_fan(is_max)
        if err:
            self._status(err)
            return
        self._save_fan_mode("max" if is_max else "auto")
        self.governor.auto_fan_locked = not is_max
        self.auto_boost = smart.AutoFanBoost(rest_until=time.monotonic() + smart.AutoFanBoost.REST_S)
        self.governor.on_manual_fan_mode("max" if is_max else "auto", time.monotonic())
        self.control.perf.set_fan_state(is_max)
        if self.tray and self.tray.act_max_fans.isChecked() != is_max:
            self.tray.act_max_fans.setChecked(is_max)
        self._status("Fan: Max 100%" if is_max else "Fan: Auto")

    def on_rapl_cap(self, pl1_w: int) -> None:
        pl1, pl2 = ui.RAPL_TIERS.get(pl1_w, (pl1_w, pl1_w + 15))
        err = hw.set_power_limits_w(pl1, pl2)
        if err:
            self._status(err)
            return
        self.governor.ceiling = (pl1, pl2)
        doc = config.load_state()
        doc.setdefault("cpu", {})["pl1_w"] = pl1
        doc["cpu"]["pl2_w"] = pl2
        config.save_state(doc)
        self.control.perf.set_rapl_limit(hw.power_limit_w() or pl1)
        self._status(f"CPU cap: {pl1}W / {pl2}W")

    def on_guard_toggled(self, enabled: bool) -> None:
        if enabled:
            err = self.governor.start(time.monotonic())
            if err:
                self._status(err)
                self.control.perf.set_guard_state(False)
                return
        else:
            self.governor.stop()
            if self._fan_mode == "auto" and hw.max_fan() is True:
                hw.set_max_fan(False)
                self.control.perf.set_fan_state(False)
        config.save_governor(baby_smart=self.governor.enabled, smart=False)
        self.control.perf.set_guard_state(self.governor.enabled)
        if self.tray and self.tray.act_guard.isChecked() != self.governor.enabled:
            self.tray.act_guard.setChecked(self.governor.enabled)
        self._status("Thermal Guard ON" if self.governor.enabled else "Thermal Guard OFF")

    # ------------------------------------------------------------ Keyboard RGB

    def _sync_keyboard_ui(self) -> None:
        is_off = state.keyboard_is_off()
        levels = [hw.zone_brightness(z) for z in hw.ZONES]
        pct = round(max(levels, default=0) * 100 / hw.LED_MAX)
        colors = {z: hw.zone_colour(z) for z in hw.ZONES}
        self.control.keyboard.sync_from_hw(is_off, pct, colors)

    def on_keyboard_power(self) -> None:
        if state.keyboard_is_off():
            self._kb_off_locked = False
            state.keyboard_on()
            self._status("Keyboard ON")
        else:
            self._kb_off_locked = True
            state.keyboard_off()
            self._status("Keyboard OFF")
        self._sync_keyboard_ui()

    def on_keyboard_brightness(self, percent: int) -> None:
        if percent <= 0:
            self._kb_off_locked = True
            state.keyboard_off()
        else:
            self._kb_off_locked = False
            level = max(1, min(hw.LED_MAX, round(percent * hw.LED_MAX / 100)))
            for zone in hw.ZONES:
                hw.set_zone_brightness(zone, level)
            state.remember_lighting()
        self._sync_keyboard_ui()

    def on_keyboard_preset(self, key: str) -> None:
        if key == "stealth":
            self._kb_off_locked = True
            effects.apply_layout("stealth")
            state.keyboard_off()
            self._status("Keyboard: Stealth (OFF)")
        else:
            self._kb_off_locked = False
            effects.apply_layout(key)
            state.remember_lighting()
            self._status(f"Keyboard: {effects.LAYOUTS.get(key, {}).get('title', key)}")
        self._sync_keyboard_ui()

    def on_zone_color_picked(self, zone: str, rgb: tuple) -> None:
        hw.set_zone_colour(zone, rgb)
        if not self._kb_off_locked and hw.zone_brightness(zone) == 0:
            hw.set_zone_brightness(zone, hw.LED_MAX)
        state.remember_lighting()
        self._sync_keyboard_ui()

    # ------------------------------------------------------------------ Footer

    def on_autostart_toggled(self, enabled: bool) -> None:
        err = state.set_autostart(enabled)
        if err:
            self._status(err)
        else:
            self._status("Autostart enabled" if enabled else "Autostart disabled")

    def on_limiter_toggled(self, enabled: bool) -> None:
        self.audio_engine.limiter_enabled = enabled
        if enabled:
            preset = "hp" if "hp" in self.audio_engine.presets else next(iter(self.audio_engine.presets), None)
            if preset:
                err = self.audio_engine.apply(preset)
                if err:
                    self._status(err)
                    self.control.footer.set_limiter(False)
                    return
            self._status("PipeWire Limiter ON")
        else:
            self.audio_engine.stop()
            self._status("PipeWire Limiter OFF")

    # ------------------------------------------------------- Telemetry & Sleep

    def on_telemetry_updated(self, snapshot: dict) -> None:
        self._last_snapshot = snapshot
        sensors = snapshot.get("sensors") or {}
        gpu_data = snapshot.get("gpu") or {}
        ps = snapshot.get("power_source") or {}
        prof = snapshot.get("profile")
        max_f = snapshot.get("max_fan")
        limit_w = snapshot.get("power_limit_w")

        # Auto Fan: Max only while AutoFanBoost asks for it; in manual Max, re-assert across EC watchdog resets
        if self._fan_mode == "auto":
            boost = self.auto_boost.step(sensors.get("cpu_temp"), time.monotonic())
            if max_f is not None and max_f != boost and hw.set_max_fan(boost) is None:
                max_f = boost
        elif self._fan_mode == "max" and max_f is False:
            if hw.set_max_fan(True) is None:
                max_f = True

        # Tick Thermal Guard on every telemetry sample (even when hidden)
        if self.governor.enabled:
            self.governor.tick(
                sensors.get("cpu_temp"),
                gpu_data.get("temp"),
                ps.get("on_ac"),
                time.monotonic(),
            )

        if self.tray:
            self.tray.refresh(
                sensors, gpu_data, prof,
                wattage=snapshot.get("wattage"),
                max_fan=max_f,
                limit_w=limit_w,
                guard_enabled=self.governor.enabled,
            )

        if not self.isVisible():
            return

        self.control.vitals.update_vitals(snapshot)
        self.control.perf.set_fan_state(max_f)
        self.control.perf.set_rapl_limit(limit_w)

    def _on_prepare_for_sleep(self, sleeping: bool) -> None:
        if sleeping and self.worker:
            self.worker.set_ui_state(False)

    def _schedule_resume_recovery(self) -> None:
        QtCore.QTimer.singleShot(1000, self.on_system_resumed)

    def on_system_resumed(self) -> None:
        """Restore active profile, keyboard OFF state, and governor after wake."""
        wanted = config.active_profile()
        for attempt in range(2):
            try:
                hw.set_platform_profile(wanted)
                break
            except OSError:
                if attempt == 0:
                    time.sleep(0.15)

        self._keep_watt_cap()
        actual = hw.profile() or wanted
        self.governor.reset_state()
        self.governor.sync_profile(actual)
        self.control.perf.set_active_profile(actual)

        # Keep keyboard OFF after wake if user turned it off (EC resets LEDs on resume)
        if self._kb_off_locked or _saved_keyboard_is_off():
            state.keyboard_off()
            self._sync_keyboard_ui()

        if self.tray:
            self.tray.verify_presence()
            self.tray.refresh(
                self._last_snapshot.get("sensors") or {},
                self._last_snapshot.get("gpu") or {},
                actual,
                max_fan=hw.max_fan(),
                guard_enabled=self.governor.enabled,
            )
        if self.server:
            self.server.verify_or_rebind()
        if self.worker:
            self.worker.set_ui_state(self.isVisible())
            self.worker.trigger_poll()

    # -------------------------------------------------------- Window Lifecycle

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        if self.worker:
            self.worker.set_ui_state(True)
            self.worker.trigger_poll()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        super().hideEvent(event)
        if self.worker:
            self.worker.set_ui_state(False)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self._quitting and self.tray and state.settings().get("close_to_tray", True):
            event.ignore()
            self.hide()
            return
        self._release()
        super().closeEvent(event)

    def show_from_tray(self, _token: str | None = None) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def _release(self) -> None:
        if self.worker:
            self.worker.stop()
        if self.governor.enabled:
            self.governor.stop()
        if self.sleep_monitor:
            self.sleep_monitor.close()
        if self.tray:
            self.tray.hide()

    def quit_properly(self) -> None:
        self._quitting = True
        self._release()
        app_inst = QtCore.QCoreApplication.instance()
        if app_inst is not None:
            app_inst.quit()


MyOmenWindow = Window


# ------------------------------------------------------------ Single Instance

def _instance_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(runtime, f"myomen-{os.getuid()}.sock")


def _cleanup_dead_socket(path: str) -> None:
    if not os.path.exists(path):
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            sock.connect(path)
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass


def _hand_over(show: bool) -> bool:
    path = _instance_path()
    if not os.path.exists(path):
        return False
    token = os.environ.get("XDG_ACTIVATION_TOKEN") or os.environ.get("DESKTOP_STARTUP_ID") or ""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.8)
            client.connect(path)
            payload = ("show " + token + "\n").encode() if show else b"ping\n"
            client.sendall(payload)
        return True
    except OSError:
        _cleanup_dead_socket(path)
        return False


class InstanceServer(QtCore.QObject):
    def __init__(self, on_show) -> None:
        super().__init__()
        self.on_show = on_show
        self.path = _instance_path()
        _cleanup_dead_socket(self.path)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.server.bind(self.path)
        except OSError:
            _cleanup_dead_socket(self.path)
            try:
                os.unlink(self.path)
            except OSError:
                pass
            self.server.bind(self.path)
        os.chmod(self.path, 0o600)
        self.server.listen(4)
        self.server.setblocking(False)
        self.notifier = QtCore.QSocketNotifier(
            self.server.fileno(), QtCore.QSocketNotifier.Type.Read, self
        )
        self.notifier.activated.connect(self._accept)
        atexit.register(self.close)

    def _accept(self, *_) -> None:
        try:
            client, _ = self.server.accept()
        except OSError:
            return
        with client:
            client.settimeout(0.5)
            try:
                msg = client.recv(1024)
            except OSError:
                msg = b""
        if msg.startswith(b"show"):
            token = msg[4:].decode(errors="replace").strip()
            self.on_show(token or None)

    def verify_or_rebind(self) -> None:
        try:
            if not os.path.exists(self.path):
                self.notifier.setEnabled(False)
                try:
                    self.server.close()
                except Exception:
                    pass
                self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.server.bind(self.path)
                os.chmod(self.path, 0o600)
                self.server.listen(4)
                self.server.setblocking(False)
                self.notifier = QtCore.QSocketNotifier(
                    self.server.fileno(), QtCore.QSocketNotifier.Type.Read, self
                )
                self.notifier.activated.connect(self._accept)
            else:
                self.notifier.setEnabled(True)
        except Exception as exc:
            logging.error("InstanceServer rebind failed: %s", exc)

    def close(self) -> None:
        try:
            self.notifier.setEnabled(False)
            self.server.close()
        except Exception:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass


def main(tray_only: bool = False) -> int:
    if "--tray" in sys.argv:
        tray_only = True

    if _hand_over(show=not tray_only):
        return 0

    QtWidgets.QApplication.setDesktopFileName("myomen")
    qt_app = QtWidgets.QApplication(sys.argv)
    qt_app.setApplicationName("MyOmen")
    qt_app.setApplicationDisplayName("MyOmen")
    qt_app.setStyle("Fusion")

    # Clean SIGTERM/SIGINT exit
    signal.signal(signal.SIGINT, lambda *_: qt_app.quit())
    signal.signal(signal.SIGTERM, lambda *_: qt_app.quit())

    if not hw.driver_present():
        QtWidgets.QMessageBox.critical(
            None, "MyOmen",
            "hp-wmi is not loaded, so there is nothing to control.\n\n"
            "Install the patched driver: see driver/INSTALL.md.",
        )
        return 1

    window = Window(tray_mode=tray_only)
    if not (tray_only and window.tray is not None):
        window.show()
        window.raise_()
        window.activateWindow()

    qt_app.setQuitOnLastWindowClosed(
        not (window.tray and state.settings().get("close_to_tray", True))
    )
    window.server = InstanceServer(window.show_from_tray)
    return qt_app.exec()


if __name__ == "__main__":
    sys.exit(main())
