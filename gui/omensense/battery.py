"""Battery Management for MyOmen — Charge limit, health monitoring, and conservation mode.

Uses sysfs and tp_smapi for ThinkPad-like charge control, or vendor-specific interfaces.
For HP OMEN, uses platform profile and RAPL for power management.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from PySide6 import QtCore


class BatteryManager(QtCore.QObject):
    """Battery charge limit, health, and conservation mode."""

    # Signals
    charge_limit_changed = QtCore.Signal(int)
    health_updated = QtCore.Signal(dict)
    error_occurred = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._charge_limit = None
        self._conservation_mode = False
        self._supported = False
        self._interface = None  # 'tp_smapi', 'natacpi', 'sysfs', 'platform'
        self._battery_path = None

    # -------------------------------------------------------------------- init

    def initialize(self) -> Optional[str]:
        """Detect battery and charge control interface."""
        # Find battery
        for bat in Path("/sys/class/power_supply").glob("BAT*"):
            self._battery_path = bat
            break

        if not self._battery_path:
            return "No battery found"

        # Check for charge control interfaces
        # 1. ThinkPad tp_smapi
        if (Path("/sys/devices/platform/smapi") / self._battery_path.name / "stop_charge_thresh").exists():
            self._interface = "tp_smapi"
            self._supported = True
        # 2. Lenovo natacpi
        elif (Path("/sys/bus/platform/drivers/ideapad_acpi") / self._battery_path.name / "conservation_mode").exists():
            self._interface = "natacpi"
            self._supported = True
        # 3. Generic sysfs charge_control_end_threshold
        elif (self._battery_path / "charge_control_end_threshold").exists():
            self._interface = "sysfs"
            self._supported = True
        # 4. ASUS/HP platform profile
        elif Path("/sys/class/platform_profile").exists():
            self._interface = "platform"
            self._supported = True  # Limited support via platform profile

        if not self._supported:
            return f"Battery found but charge control not supported on this hardware ({self._battery_path.name})"

        # Load current settings
        self._load_current_settings()
        return None

    def _load_current_settings(self):
        """Load current charge limit from hardware."""
        try:
            if self._interface == "tp_smapi":
                path = Path("/sys/devices/platform/smapi") / self._battery_path.name / "stop_charge_thresh"
                self._charge_limit = int(path.read_text().strip())
            elif self._interface == "natacpi":
                path = Path("/sys/bus/platform/drivers/ideapad_acpi") / self._battery_path.name / "conservation_mode"
                self._conservation_mode = path.read_text().strip() == "1"
                self._charge_limit = 80 if self._conservation_mode else 100
            elif self._interface == "sysfs":
                path = self._battery_path / "charge_control_end_threshold"
                self._charge_limit = int(path.read_text().strip())
            elif self._interface == "platform":
                # Try to infer from platform profile
                self._charge_limit = 100
        except Exception:
            self._charge_limit = None

    # -------------------------------------------------------------------- charge limit

    def set_charge_limit(self, percent: int) -> Optional[str]:
        """Set battery charge limit (0-100)."""
        if not self._supported:
            return "Charge control not supported on this hardware"

        if not (20 <= percent <= 100):
            return "Charge limit must be between 20% and 100%"

        try:
            if self._interface == "tp_smapi":
                path = Path("/sys/devices/platform/smapi") / self._battery_path.name / "stop_charge_thresh"
                path.write_text(str(percent))
            elif self._interface == "natacpi":
                path = Path("/sys/bus/platform/drivers/ideapad_acpi") / self._battery_path.name / "conservation_mode"
                path.write_text("1" if percent <= 80 else "0")
                self._conservation_mode = percent <= 80
            elif self._interface == "sysfs":
                path = self._battery_path / "charge_control_end_threshold"
                path.write_text(str(percent))
            elif self._interface == "platform":
                # Use platform profile for power management
                from . import hw
                if percent <= 80:
                    hw.set_profile("balanced")  # Conservative
                else:
                    hw.set_profile("performance")
        except PermissionError:
            return "Permission denied — run with appropriate privileges or install udev rules"
        except Exception as e:
            return f"Failed to set charge limit: {e}"

        self._charge_limit = percent
        self._save_settings()
        self.charge_limit_changed.emit(percent)
        return None

    def get_charge_limit(self) -> Optional[int]:
        return self._charge_limit

    def is_conservation_mode(self) -> bool:
        return self._conservation_mode

    # -------------------------------------------------------------------- health

    def read_health(self) -> dict:
        """Read battery health information."""
        health = {
            "present": False,
            "capacity_percent": None,
            "design_capacity_mah": None,
            "current_capacity_mah": None,
            "health_percent": None,
            "cycle_count": None,
            "voltage_v": None,
            "current_ma": None,
            "status": None,
            "technology": None,
        }

        if not self._battery_path:
            return health

        try:
            health["present"] = True

            # Capacity
            cap_now = self._read_int(self._battery_path / "capacity")
            health["capacity_percent"] = cap_now

            # Voltage (needed for µWh -> mAh conversion on energy_* batteries)
            volt = self._read_int(self._battery_path / "voltage_now")
            volt_design = self._read_int(self._battery_path / "voltage_min_design") or volt
            if volt:
                health["voltage_v"] = volt / 1_000_000  # µV to V

            # Design & full capacity: support both charge_* (µAh) and energy_* (µWh)
            design = self._read_int(self._battery_path / "charge_full_design")
            current = self._read_int(self._battery_path / "charge_full")
            if design and current:
                health["design_capacity_mah"] = design // 1000
                health["current_capacity_mah"] = current // 1000
                health["health_percent"] = round((current / design) * 100, 1)
            else:
                e_design = self._read_int(self._battery_path / "energy_full_design")
                e_full = self._read_int(self._battery_path / "energy_full")
                if e_design and e_full:
                    health["health_percent"] = round((e_full / e_design) * 100, 1)
                    v_ref = (volt_design / 1_000_000) if volt_design else 11.55
                    health["design_capacity_mah"] = int(round((e_design / 1000.0) / v_ref))
                    health["current_capacity_mah"] = int(round((e_full / 1000.0) / v_ref))

            # Cycle count
            cycles = self._read_int(self._battery_path / "cycle_count")
            health["cycle_count"] = cycles

            # Current (support both current_now µA and power_now µW)
            curr = self._read_int(self._battery_path / "current_now")
            if curr is not None:
                health["current_ma"] = curr // 1000  # µA to mA
            else:
                pwr = self._read_int(self._battery_path / "power_now")
                if pwr is not None and volt:
                    health["current_ma"] = int(round((pwr / volt) * 1000))

            # Status
            health["status"] = self._read_str(self._battery_path / "status")

            # Technology
            health["technology"] = self._read_str(self._battery_path / "technology")

        except Exception:
            pass

        return health

    def _read_int(self, path: Path) -> Optional[int]:
        try:
            return int(path.read_text().strip())
        except Exception:
            return None

    def _read_str(self, path: Path) -> Optional[str]:
        try:
            return path.read_text().strip()
        except Exception:
            return None

    # -------------------------------------------------------------------- settings

    def _save_settings(self):
        from . import state, config
        bat_state = {
            "charge_limit": self._charge_limit,
            "conservation_mode": self._conservation_mode,
        }
        state.set_setting("battery", bat_state)
        config.save_battery(bat_state)


# Global instance
_battery_manager: Optional[BatteryManager] = None


def battery_manager() -> BatteryManager:
    global _battery_manager
    if _battery_manager is None:
        _battery_manager = BatteryManager()
    return _battery_manager


def initialize() -> Optional[str]:
    return battery_manager().initialize()
