"""Regression tests ensuring keyboard backlight OFF stays OFF across all controls, restarts, and sleep/wake."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_GUI = str(REPO_ROOT / "gui")
if LOCAL_GUI not in sys.path:
    sys.path.insert(0, LOCAL_GUI)

from PySide6 import QtWidgets
from omensense import app, config, effects, hw, state


class _FakeLeds:
    """In-memory fake for hw zone colour/brightness sysfs."""

    def __init__(self, brightness: int = 255):
        self.colours = {z: (255, 182, 193) for z in hw.ZONES}
        self.brightness = {z: brightness for z in hw.ZONES}

    def zone_colour(self, zone: str) -> tuple:
        return self.colours[zone]

    def zone_brightness(self, zone: str) -> int:
        return self.brightness[zone]

    def set_zone_colour(self, zone: str, rgb: tuple):
        self.colours[zone] = tuple(rgb)
        return None

    def set_zone_brightness(self, zone: str, level: int):
        self.brightness[zone] = int(level)
        return None

    def all_off(self) -> bool:
        return all(self.brightness[z] == 0 for z in hw.ZONES)


def _patch_leds(fake: _FakeLeds):
    return mock.patch.multiple(
        hw,
        zone_colour=fake.zone_colour,
        zone_brightness=fake.zone_brightness,
        set_zone_colour=fake.set_zone_colour,
        set_zone_brightness=fake.set_zone_brightness,
    )


def _ensure_qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_stealth_layout_turns_brightness_off():
    fake = _FakeLeds(brightness=255)
    with _patch_leds(fake):
        problems = effects.apply_layout("stealth")
    assert problems == []
    assert fake.all_off(), f"Stealth layout left zones lit: {fake.brightness}"


def test_v2_keyboard_off_stays_off_across_telemetry_and_sleep(tmp_path, monkeypatch):
    _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    fake = _FakeLeds(brightness=255)

    with _patch_leds(fake):
        win = app.Window(tray_mode=True)
        try:
            # 1. Master OFF button turns all 4 zones to 0
            win.on_keyboard_power()
            assert fake.all_off(), f"on_keyboard_power did not turn all zones off: {fake.brightness}"
            assert win.control.keyboard.power_button.text() == "OFF"

            # 2. Repeated telemetry updates must NEVER turn LEDs back on
            for _ in range(5):
                win.on_telemetry_updated({"sensors": {"cpu_temp": 60, "fans": [2000, 2200]}, "gpu": {}, "power_source": {"on_ac": True}})
            assert fake.all_off(), f"telemetry update turned LEDs back on: {fake.brightness}"

            # 3. Simulate EC resetting LEDs to 255 during sleep -> on_system_resumed re-enforces OFF
            for z in hw.ZONES:
                fake.brightness[z] = 255
            win.on_system_resumed()
            assert fake.all_off(), f"on_system_resumed left LEDs on after sleep: {fake.brightness}"
            assert win.control.keyboard.power_button.text() == "OFF"

            # 4. Turning back on restores previous brightness, then Stealth turns off again
            win.on_keyboard_power()
            assert all(fake.brightness[z] == 255 for z in hw.ZONES)
            assert win.control.keyboard.power_button.text() == "ON"

            win.on_keyboard_preset("stealth")
            assert fake.all_off(), f"Stealth preset left LEDs on: {fake.brightness}"
            assert win.control.keyboard.power_button.text() == "OFF"

            # 5. Brightness slider to 0% turns all 4 zones off
            win.on_keyboard_power()
            assert all(fake.brightness[z] == 255 for z in hw.ZONES)
            win.on_keyboard_brightness(0)
            assert fake.all_off(), f"brightness 0% left zones lit: {fake.brightness}"
            assert win.control.keyboard.power_button.text() == "OFF"
        finally:
            win._release()
            win.close()


def test_startup_respects_saved_keyboard_off(tmp_path, monkeypatch):
    _ensure_qapp()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    fake = _FakeLeds(brightness=255)

    with _patch_leds(fake):
        config.save_theme(accent_color="#ffb6ba", layout_name="cotton-candy", theme_mode="manual")
        state.keyboard_off()
        assert fake.all_off()

        # Simulate EC resetting LEDs to 255 on boot before Window launches
        for z in hw.ZONES:
            fake.brightness[z] = 255

        win = app.Window(tray_mode=True)
        try:
            assert fake.all_off(), f"Window startup turned keyboard back on: {fake.brightness}"
            assert win.control.keyboard.power_button.text() == "OFF"
        finally:
            win._release()
            win.close()
