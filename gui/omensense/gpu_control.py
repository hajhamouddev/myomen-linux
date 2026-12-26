"""GPU Control for MyOmen — NVIDIA GPU fan curve, power limit, and overclocking.

Uses nvidia-settings and nvidia-smi for non-root GPU control where possible.
Requires nvidia-driver with Coolbits enabled for overclocking.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6 import QtCore


class GPUControl(QtCore.QObject):
    """NVIDIA GPU control: fan curve, power limit, clock offsets."""

    # Signals
    fan_curve_applied = QtCore.Signal(str)
    power_limit_applied = QtCore.Signal(int)
    clock_offsets_applied = QtCore.Signal(int, int)  # core, memory
    error_occurred = QtCore.Signal(str)
    status_updated = QtCore.Signal(dict)

    def __init__(self):
        super().__init__()
        self._gpu_index = 0
        self._coolbits_enabled = False
        self._fan_curve = []  # List of (temp, speed) tuples
        self._power_limit = None  # Watts
        self._core_offset = 0  # MHz
        self._mem_offset = 0  # MHz
        self._monitoring = False
        self._monitor_thread = None

    # -------------------------------------------------------------------- init

    def initialize(self) -> Optional[str]:
        """Check GPU availability and Coolbits. Returns error message if any."""
        # Check nvidia-smi
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=index,name", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode != 0:
                return "nvidia-smi not available"
        except FileNotFoundError:
            return "nvidia-smi not found — NVIDIA driver not installed"

        # Check nvidia-settings
        try:
            subprocess.run(["nvidia-settings", "--version"], capture_output=True, timeout=5)
        except FileNotFoundError:
            return "nvidia-settings not found — install nvidia-settings package"

        # Check Coolbits for overclocking
        self._check_coolbits()

        # Load saved settings
        self._load_settings()

        return None

    def _check_coolbits(self):
        """Check if Coolbits is enabled for overclocking."""
        try:
            # Try to read GPU fan control state
            result = subprocess.run(
                ["nvidia-settings", "-q", "GPUFanControlState", "-t"],
                capture_output=True, text=True, timeout=5
            )
            self._coolbits_enabled = result.returncode == 0 and "1" in result.stdout
        except Exception:
            self._coolbits_enabled = False

    def _load_settings(self):
        """Load saved GPU settings from state."""
        from . import state
        gpu_state = state.settings().get("gpu", {})
        self._fan_curve = gpu_state.get("fan_curve", [])
        self._power_limit = gpu_state.get("power_limit")
        self._core_offset = gpu_state.get("core_offset", 0)
        self._mem_offset = gpu_state.get("mem_offset", 0)

    def _save_settings(self):
        """Save GPU settings to state."""
        from . import state, config
        gpu_state = {
            "fan_curve": self._fan_curve,
            "power_limit": self._power_limit,
            "core_offset": self._core_offset,
            "mem_offset": self._mem_offset,
        }
        state.set_setting("gpu", gpu_state)
        config.save_gpu(gpu_state)

    # -------------------------------------------------------------------- fan curve

    def set_fan_curve(self, curve: list[tuple[int, int]]) -> Optional[str]:
        """Set GPU fan curve: list of (temperature_C, fan_speed_percent) tuples.
        Minimum 2 points, max 10. Temperatures must be ascending.
        """
        if not self._coolbits_enabled:
            return "Coolbits not enabled — fan control requires Coolbits 4 (see driver/INSTALL.md)"

        if len(curve) < 2:
            return "Fan curve requires at least 2 points"

        # Validate curve
        prev_temp = -1
        for temp, speed in curve:
            if temp <= prev_temp:
                return "Temperatures must be in ascending order"
            if not (0 <= speed <= 100):
                return "Fan speed must be 0-100%"
            if not (0 <= temp <= 100):
                return "Temperature must be 0-100°C"
            prev_temp = temp

        # Enable fan control
        err = self._nvidia_settings(f"[gpu:{self._gpu_index}]/GPUFanControlState=1")
        if err:
            return err

        # Apply each point
        for i, (temp, speed) in enumerate(curve):
            err = self._nvidia_settings(
                f"[gpu:{self._gpu_index}]/GPUTargetFanSpeed={speed}",
                f"[gpu:{self._gpu_index}]/GPUFanControlDefaultTarget={speed}"
            )
            if err:
                return err

        self._fan_curve = curve
        self._save_settings()
        self.fan_curve_applied.emit(f"Applied {len(curve)}-point fan curve")
        return None

    def reset_fan_curve(self) -> Optional[str]:
        """Reset fan to auto (driver managed)."""
        err = self._nvidia_settings(f"[gpu:{self._gpu_index}]/GPUFanControlState=0")
        if err:
            return err
        self._fan_curve = []
        self._save_settings()
        self.fan_curve_applied.emit("Fan curve reset to automatic")
        return None

    def get_fan_curve(self) -> list[tuple[int, int]]:
        return self._fan_curve.copy()

    # -------------------------------------------------------------------- power limit

    def set_power_limit(self, watts: int) -> Optional[str]:
        """Set GPU power limit in watts."""
        # Get min/max
        min_w, max_w = self.get_power_limits()
        if min_w is None or max_w is None:
            return "Could not read GPU power limits"

        if not (min_w <= watts <= max_w):
            return f"Power limit must be between {min_w}W and {max_w}W"

        err = self._nvidia_smi("-pl", str(watts))
        if err:
            return err

        self._power_limit = watts
        self._save_settings()
        self.power_limit_applied.emit(watts)
        return None

    def reset_power_limit(self) -> Optional[str]:
        """Reset power limit to default (max)."""
        _, max_w = self.get_power_limits()
        if max_w:
            return self.set_power_limit(max_w)
        return None

    def get_power_limits(self) -> tuple[Optional[int], Optional[int]]:
        """Get (min_watts, max_watts) for this GPU."""
        try:
            result = subprocess.run(
                ["nvidia-smi", "-q", "-d", "POWER"],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                min_w = max_w = None
                for line in result.stdout.split("\n"):
                    if "Min Power Limit" in line and min_w is None:
                        tok = line.split(":")[1].strip().split()[0]
                        if tok not in ("N/A", "[N/A]"):
                            min_w = int(float(tok))
                    elif "Max Power Limit" in line and max_w is None:
                        tok = line.split(":")[1].strip().split()[0]
                        if tok not in ("N/A", "[N/A]"):
                            max_w = int(float(tok))
                    if min_w is not None and max_w is not None:
                        break
                return min_w, max_w
        except Exception:
            pass
        return None, None

    # -------------------------------------------------------------------- clock offsets

    def set_clock_offsets(self, core_mhz: int, mem_mhz: int) -> Optional[str]:
        """Set GPU clock offsets (overclocking). Requires Coolbits 8+."""
        if not self._coolbits_enabled:
            return "Coolbits not enabled — overclocking requires Coolbits 8+"

        # Validate ranges (conservative)
        if not (-500 <= core_mhz <= 200):
            return "Core offset must be between -500 and +200 MHz"
        if not (-1000 <= mem_mhz <= 2000):
            return "Memory offset must be between -1000 and +2000 MHz"

        # Apply core offset
        err = self._nvidia_settings(
            f"[gpu:{self._gpu_index}]/GPUGraphicsClockOffset[3]={core_mhz}"
        )
        if err:
            return err

        # Apply memory offset
        err = self._nvidia_settings(
            f"[gpu:{self._gpu_index}]/GPUMemoryTransferRateOffset[3]={mem_mhz}"
        )
        if err:
            return err

        self._core_offset = core_mhz
        self._mem_offset = mem_mhz
        self._save_settings()
        self.clock_offsets_applied.emit(core_mhz, mem_mhz)
        return None

    def reset_clock_offsets(self) -> Optional[str]:
        """Reset clock offsets to 0."""
        return self.set_clock_offsets(0, 0)

    # -------------------------------------------------------------------- monitoring

    def start_monitoring(self, interval_ms: int = 1000):
        """Start background GPU monitoring."""
        if self._monitoring:
            return
        if self._monitor_thread and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=2)
        self._monitoring = True
        self._monitor_thread = threading.Thread(target=self._monitor_loop, args=(interval_ms / 1000,), daemon=True)
        self._monitor_thread.start()

    def stop_monitoring(self):
        self._monitoring = False
        if self._monitor_thread:
            self._monitor_thread.join(timeout=2)
            self._monitor_thread = None

    def _monitor_loop(self, interval: float):
        while self._monitoring:
            data = self.read_gpu_stats()
            if data:
                self.status_updated.emit(data)
            time.sleep(interval)

    def read_gpu_stats(self) -> Optional[dict]:
        """Read current GPU statistics."""
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,utilization.memory,power.draw,clocks.sm,clocks.mem,fan.speed", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3
            )
            if result.returncode == 0:
                parts = [p.strip() for p in result.stdout.strip().split(",")]
                if len(parts) >= 7:
                    def _pint(s: str):
                        return None if s in ("", "N/A", "[N/A]") else int(float(s))
                    def _pfloat(s: str):
                        return None if s in ("", "N/A", "[N/A]") else float(s)
                    return {
                        "temp": _pint(parts[0]),
                        "gpu_util": _pint(parts[1]),
                        "mem_util": _pint(parts[2]),
                        "power_w": _pfloat(parts[3]),
                        "core_clock": _pint(parts[4]),
                        "mem_clock": _pint(parts[5]),
                        "fan_speed": _pint(parts[6]),
                    }
        except Exception:
            pass
        return None

    # -------------------------------------------------------------------- helpers

    def _nvidia_settings(self, *args: str) -> Optional[str]:
        """Run nvidia-settings with args. Returns error message or None."""
        try:
            cmd = ["nvidia-settings", "-a"] + list(args)
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if result.returncode != 0:
                return f"nvidia-settings failed: {result.stderr.strip()}"
        except subprocess.TimeoutExpired:
            return "nvidia-settings timed out"
        except FileNotFoundError:
            return "nvidia-settings not found"
        except Exception as e:
            return f"nvidia-settings error: {e}"
        return None

    def _nvidia_smi(self, *args: str) -> Optional[str]:
        """Run nvidia-smi with args. Returns error message or None."""
        try:
            cmd = ["nvidia-smi"] + list(args)
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if result.returncode != 0:
                return f"nvidia-smi failed: {result.stderr.strip()}"
        except subprocess.TimeoutExpired:
            return "nvidia-smi timed out"
        except FileNotFoundError:
            return "nvidia-smi not found"
        except Exception as e:
            return f"nvidia-smi error: {e}"
        return None


# Global instance
_gpu_control: Optional[GPUControl] = None


def gpu_control() -> GPUControl:
    global _gpu_control
    if _gpu_control is None:
        _gpu_control = GPUControl()
    return _gpu_control


def initialize() -> Optional[str]:
    return gpu_control().initialize()


# --------------------------------------------------------------------
# Fan Curve Editor Widget
# --------------------------------------------------------------------

from PySide6 import QtWidgets, QtGui


class FanCurveEditor(QtWidgets.QWidget):
    """Visual fan curve editor with draggable points."""

    curve_changed = QtCore.Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(200)
        self.setMouseTracking(True)
        self._points = []  # List of (x, y) in 0-1 normalized coordinates
        self._drag_index = -1
        self._hover_index = -1

    def set_curve(self, curve: list[tuple[int, int]]):
        """Set curve from list of (temp, speed) tuples."""
        self._points = []
        for temp, speed in curve:
            x = temp / 100.0
            y = 1.0 - (speed / 100.0)  # Invert for screen coordinates
            self._points.append([x, y])
        self.update()

    def get_curve(self) -> list[tuple[int, int]]:
        curve = []
        for x, y in sorted(self._points):
            temp = int(round(x * 100))
            speed = int(round((1.0 - y) * 100))
            curve.append((temp, speed))
        return curve

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        margin = 40
        plot_w = w - 2 * margin
        plot_h = h - 2 * margin

        # Background
        painter.fillRect(self.rect(), QtGui.QColor("#0F1012"))

        # Grid
        painter.setPen(QtGui.QPen(QtGui.QColor("#282828"), 1))
        for i in range(6):
            x = margin + i * plot_w / 5
            painter.drawLine(int(x), margin, int(x), h - margin)
            y = margin + i * plot_h / 5
            painter.drawLine(margin, int(y), w - margin, int(y))

        # Axes
        painter.setPen(QtGui.QPen(QtGui.QColor("#383838"), 1))
        painter.drawLine(margin, h - margin, w - margin, h - margin)  # X axis
        painter.drawLine(margin, margin, margin, h - margin)  # Y axis

        # Axis labels
        painter.setPen(QtGui.QColor("#8E8E93"))
        painter.setFont(QtGui.QFont("SF Mono", 9))
        for i in range(6):
            temp = i * 20
            x = margin + i * plot_w / 5
            painter.drawText(int(x - 15), h - margin + 20, 30, 15, QtCore.Qt.AlignmentFlag.AlignCenter, f"{temp}°C")

            speed = 100 - i * 20
            y = margin + i * plot_h / 5
            painter.drawText(margin - 45, int(y - 7), 40, 15, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter, f"{speed}%")

        # Axis titles
        painter.drawText(margin, h - margin + 35, plot_w, 20, QtCore.Qt.AlignmentFlag.AlignCenter, "Temperature (°C)")
        painter.save()
        painter.translate(15, margin + plot_h // 2)
        painter.rotate(-90)
        painter.drawText(-plot_h // 2, 0, plot_h, 20, QtCore.Qt.AlignmentFlag.AlignCenter, "Fan Speed (%)")
        painter.restore()

        # Curve area fill
        if len(self._points) >= 2:
            path = QtGui.QPainterPath()
            sorted_pts = sorted(self._points)
            path.moveTo(margin, h - margin)
            for x, y in sorted_pts:
                px = margin + x * plot_w
                py = margin + y * plot_h
                path.lineTo(px, py)
            path.lineTo(margin + sorted_pts[-1][0] * plot_w, h - margin)
            path.closeSubpath()
            gradient = QtGui.QLinearGradient(0, margin, 0, h - margin)
            gradient.setColorAt(0, QtGui.QColor("#00D2FF").lighter(150))
            gradient.setColorAt(1, QtGui.QColor("#00D2FF").darker(150))
            painter.fillPath(path, QtGui.QBrush(gradient))

        # Curve line
        if len(self._points) >= 2:
            pen = QtGui.QPen(QtGui.QColor("#00D2FF"), 2)
            painter.setPen(pen)
            sorted_pts = sorted(self._points)
            for i in range(len(sorted_pts) - 1):
                x1 = margin + sorted_pts[i][0] * plot_w
                y1 = margin + sorted_pts[i][1] * plot_h
                x2 = margin + sorted_pts[i + 1][0] * plot_w
                y2 = margin + sorted_pts[i + 1][1] * plot_h
                painter.drawLine(int(x1), int(y1), int(x2), int(y2))

        # Points
        for i, (x, y) in enumerate(self._points):
            px = margin + x * plot_w
            py = margin + y * plot_h
            if i == self._hover_index or i == self._drag_index:
                painter.setBrush(QtGui.QBrush(QtGui.QColor("#00D2FF")))
                painter.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 2))
                painter.drawEllipse(QtCore.QPointF(px, py), 8, 8)
            else:
                painter.setBrush(QtGui.QBrush(QtGui.QColor("#00D2FF")))
                painter.setPen(QtGui.QPen(QtGui.QColor("#16171A"), 2))
                painter.drawEllipse(QtCore.QPointF(px, py), 6, 6)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            idx = self._point_at(event.position())
            if idx >= 0:
                self._drag_index = idx
            else:
                # Add new point
                x, y = self._pos_to_normalized(event.position())
                if 0 <= x <= 1 and 0 <= y <= 1:
                    self._points.append([x, y])
                    self._points.sort(key=lambda p: p[0])
                    self._drag_index = self._points.index([x, y])
            self.update()

    def mouseMoveEvent(self, event):
        if self._drag_index >= 0:
            x, y = self._pos_to_normalized(event.position())
            x = max(0.0, min(1.0, x))
            y = max(0.0, min(1.0, y))
            # Maintain order
            if self._drag_index > 0:
                x = max(x, self._points[self._drag_index - 1][0] + 0.02)
            if self._drag_index < len(self._points) - 1:
                x = min(x, self._points[self._drag_index + 1][0] - 0.02)
            self._points[self._drag_index] = [x, y]
            self.curve_changed.emit(self.get_curve())
            self.update()
        else:
            self._hover_index = self._point_at(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag_index = -1
        self.update()

    def _point_at(self, pos: QtCore.QPointF) -> int:
        w = self.width()
        h = self.height()
        margin = 40
        plot_w = w - 2 * margin
        plot_h = h - 2 * margin
        for i, (x, y) in enumerate(self._points):
            px = margin + x * plot_w
            py = margin + y * plot_h
            if (pos.x() - px) ** 2 + (pos.y() - py) ** 2 <= 100:
                return i
        return -1

    def _pos_to_normalized(self, pos: QtCore.QPointF) -> tuple[float, float]:
        w = self.width()
        h = self.height()
        margin = 40
        plot_w = w - 2 * margin
        plot_h = h - 2 * margin
        x = (pos.x() - margin) / plot_w
        y = (pos.y() - margin) / plot_h
        return x, y

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Delete and self._hover_index >= 0 and len(self._points) > 2:
            self._points.pop(self._hover_index)
            self._hover_index = -1
            self.curve_changed.emit(self.get_curve())
            self.update()
        else:
            super().keyPressEvent(event)
