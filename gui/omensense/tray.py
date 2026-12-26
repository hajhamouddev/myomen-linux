"""Lean, state-gated system tray for MyOmen v2 (zero DBus spam)."""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import hw

_ICON_CANDIDATES = (
    Path("/usr/share/icons/hicolor/scalable/apps/myomen.svg"),
    Path.home() / ".local/share/icons/hicolor/scalable/apps/myomen.svg",
    Path("/usr/share/pixmaps/myomen.svg"),
)


def _title(name: str | None) -> str:
    return hw.PROFILE_TITLES.get(name, name.capitalize() if name else "--")


def make_dynamic_tray_icon(
    cpu_temp: int | None = None,
    gpu_temp: int | None = None,
    profile: str | None = None,
) -> QtGui.QIcon:
    """Generate crisp 24x24 and 48x48 HiDPI OMEN diamond icon with temp status dot."""
    icon = QtGui.QIcon()
    for dpr in (1.0, 2.0):
        size = int(24 * dpr)
        pixmap = QtGui.QPixmap(size, size)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        pixmap.setDevicePixelRatio(dpr)

        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        diamond = QtGui.QPolygonF([
            QtCore.QPointF(12, 3),
            QtCore.QPointF(21, 12),
            QtCore.QPointF(12, 21),
            QtCore.QPointF(3, 12),
        ])

        if profile in ("performance", "max"):
            c1, c2 = QtGui.QColor("#EF4444"), QtGui.QColor("#F59E0B")
        elif profile == "low-power":
            c1, c2 = QtGui.QColor("#22C55E"), QtGui.QColor("#3B82F6")
        else:
            c1, c2 = QtGui.QColor("#3B82F6"), QtGui.QColor("#1D4ED8")

        grad = QtGui.QLinearGradient(3, 3, 21, 21)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)

        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 190), 1.1))
        painter.setBrush(QtGui.QBrush(grad))
        painter.drawPolygon(diamond)

        temps = [t for t in (cpu_temp, gpu_temp) if t is not None]
        max_t = max(temps) if temps else None
        if max_t is None:
            dot = QtGui.QColor("#6B7280")
        elif max_t >= 86:
            dot = QtGui.QColor("#EF4444")
        elif max_t >= 72:
            dot = QtGui.QColor("#F59E0B")
        else:
            dot = QtGui.QColor("#22C55E")

        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(15, 17, 21, 235))
        painter.drawEllipse(QtCore.QRectF(14.5, 14.5, 7.0, 7.0))
        painter.setBrush(dot)
        painter.drawEllipse(QtCore.QRectF(15.5, 15.5, 5.0, 5.0))
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class Tray(QtWidgets.QSystemTrayIcon):
    """State-gated tray icon and menu; never emits redundant DBus SNI updates."""

    def __init__(self, window) -> None:
        initial = next((QtGui.QIcon(str(p)) for p in _ICON_CANDIDATES if p.is_file()), None)
        if initial is None or initial.isNull():
            initial = make_dynamic_tray_icon(None, None, "balanced")

        super().__init__(initial, window)
        self.window = window
        self._last_icon_key = None
        self._last_temp_text = None
        self._last_fans_text = None
        self._last_tooltip = None

        self.setToolTip("MyOmen")
        app_inst = QtCore.QCoreApplication.instance()
        if app_inst is not None:
            app_inst.aboutToQuit.connect(self.hide)

        self.menu = QtWidgets.QMenu()

        # Live telemetry header (disabled info items)
        self.act_temp = QtGui.QAction("CPU: --°C  ·  GPU: --°C", self)
        self.act_temp.setEnabled(False)
        self.menu.addAction(self.act_temp)

        self.act_fans = QtGui.QAction("Fans: -- / -- RPM", self)
        self.act_fans.setEnabled(False)
        self.menu.addAction(self.act_fans)
        self.menu.addSeparator()

        # Power mode radio group
        self.power_group = QtGui.QActionGroup(self)
        self.power_group.setExclusive(True)
        self.power_actions: dict[str, QtGui.QAction] = {}
        for mode, label in (
            ("balanced", "Balanced"),
            ("performance", "Performance"),
            ("max", "Max Overdrive"),
        ):
            act = QtGui.QAction(label, self)
            act.setCheckable(True)
            act.triggered.connect(lambda _c=False, m=mode: self.window.on_power_profile_selected(m))
            self.power_group.addAction(act)
            self.menu.addAction(act)
            self.power_actions[mode] = act

        self.menu.addSeparator()

        self.act_guard = QtGui.QAction("Thermal Guard", self)
        self.act_guard.setCheckable(True)
        self.act_guard.triggered.connect(lambda c: self.window.on_guard_toggled(c) if hasattr(self.window, "on_guard_toggled") else None)
        self.menu.addAction(self.act_guard)

        self.act_max_fans = QtGui.QAction("Max Fans (100%)", self)
        self.act_max_fans.setCheckable(True)
        self.act_max_fans.triggered.connect(lambda c: self.window.on_fan_mode("max" if c else "auto") if hasattr(self.window, "on_fan_mode") else None)
        self.menu.addAction(self.act_max_fans)

        self.act_kb_toggle = QtGui.QAction("Keyboard Backlight (On/Off)", self)
        self.act_kb_toggle.triggered.connect(lambda: self.window.on_keyboard_power() if hasattr(self.window, "on_keyboard_power") else None)
        self.menu.addAction(self.act_kb_toggle)

        self.menu.addSeparator()

        self.act_open = QtGui.QAction("Open MyOmen", self)
        self.act_open.triggered.connect(lambda: self.window.show_from_tray() if hasattr(self.window, "show_from_tray") else self.window.show())
        self.menu.addAction(self.act_open)

        self.act_quit = QtGui.QAction("Quit", self)
        self.act_quit.triggered.connect(self.quit_app)
        self.menu.addAction(self.act_quit)

        self.menu.setDefaultAction(self.act_open)
        self.setContextMenu(self.menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason=QtWidgets.QSystemTrayIcon.ActivationReason.Trigger) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.window.isVisible():
                self.window.hide()
            else:
                self.window.show_from_tray()

    def verify_presence(self) -> None:
        if not self.isVisible():
            self.show()

    def quit_app(self) -> None:
        self.hide()
        self.window.quit_properly()

    @staticmethod
    def _temp_bucket(cpu_t: int | None, gpu_t: int | None) -> int:
        temps = [t for t in (cpu_t, gpu_t) if t is not None]
        if not temps:
            return -1
        hi = max(temps)
        if hi >= 86:
            return 3
        if hi >= 72:
            return 2
        return 1

    def refresh(
        self,
        data: dict,
        gpu_data: dict,
        profile: str | None,
        wattage: float | None = None,
        max_fan: bool | None = None,
        limit_w: int | None = None,
        guard_enabled: bool | None = None,
    ) -> None:
        cpu_t = data.get("cpu_temp")
        gpu_t = gpu_data.get("temp")
        fans = data.get("fans") or [None, None]
        f1 = f"{fans[0]}" if len(fans) > 0 and fans[0] is not None else "--"
        f2 = f"{fans[1]}" if len(fans) > 1 and fans[1] is not None else "--"

        icon_key = (profile, self._temp_bucket(cpu_t, gpu_t))
        if icon_key != self._last_icon_key:
            self._last_icon_key = icon_key
            self.setIcon(make_dynamic_tray_icon(cpu_t, gpu_t, profile))

        w_s = f" ({wattage:.0f}W)" if wattage is not None else ""
        gpu_s = "D3cold" if gpu_data.get("suspended") else (f"{gpu_t}°C" if gpu_t is not None else "--°C")
        temp_text = f"CPU: {cpu_t if cpu_t is not None else '--'}°C{w_s}  ·  GPU: {gpu_s}"
        if temp_text != self._last_temp_text:
            self._last_temp_text = temp_text
            self.act_temp.setText(temp_text)

        fans_text = f"Fans: {f1} / {f2} RPM" + (" (MAX)" if max_fan else "")
        if fans_text != self._last_fans_text:
            self._last_fans_text = fans_text
            self.act_fans.setText(fans_text)

        if profile in self.power_actions:
            for k, act in self.power_actions.items():
                want = (k == profile)
                if act.isChecked() != want:
                    act.setChecked(want)

        if guard_enabled is not None and self.act_guard.isChecked() != guard_enabled:
            self.act_guard.setChecked(guard_enabled)

        if max_fan is not None and self.act_max_fans.isChecked() != bool(max_fan):
            self.act_max_fans.setChecked(bool(max_fan))

        tip = f"MyOmen — {_title(profile)}\nCPU: {cpu_t or '--'}°C · GPU: {gpu_s}\nFans: {f1}/{f2} RPM"
        if tip != self._last_tooltip:
            self._last_tooltip = tip
            self.setToolTip(tip)
