"""MyOmen v2 — G-Helper-inspired single-window control center (460x680 px).

Obsidian Slate aesthetic (#0F1115 window, #171A21 cards, #3B82F6 accent) with
4 real hardware cards and zero fake controls:
  1. Live Vitals Strip (CPU pkg+hot core+W, GPU temp/W, Fans 1/2 RPM, Battery/AC)
  2. Performance & Cooling (Quiet/Balanced/Performance, Auto/Max Fan,
     CPU RAPL Watt Cap 25W/35W/45W, Thermal Guard)
  3. 4-Zone Keyboard (Master ON/OFF, brightness, 5 1-click presets, collapsible
     per-zone color picker)
  4. Compact Footer (Autostart, PipeWire Limiter, Driver status)
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import effects, hw

# Obsidian Slate palette
BG_WINDOW = "#0F1115"
BG_CARD = "#171A21"
BG_CONTROL = "#1F2430"
BG_CONTROL_HOVER = "#272E3D"
BORDER_CARD = "#252A36"
BORDER_CONTROL = "#2E3545"
ACCENT = "#3B82F6"
ACCENT_HOVER = "#2563EB"
TEXT_PRIMARY = "#F3F4F6"
TEXT_SECONDARY = "#9CA3AF"
TEXT_MUTED = "#6B7280"
COLOR_OK = "#22C55E"
COLOR_WARN = "#F59E0B"
COLOR_HOT = "#EF4444"

RAPL_TIERS: dict[int, tuple[int, int]] = {
    25: (25, 35),
    35: (35, 45),
    45: (45, 65),
}

KB_PRESETS: tuple[tuple[str, str, str], ...] = (
    ("ice", "Ice", "#A0E7E5"),
    ("crimson", "Crimson", "#FF1A35"),
    ("ghost", "Ghost", "#F8F9FA"),
    ("cyberpunk", "Cyber", "#FF007F"),
    ("stealth", "Stealth", "#2E3545"),
)

STYLESHEET = f"""
QMainWindow, QWidget#Root {{
    background-color: {BG_WINDOW};
    color: {TEXT_PRIMARY};
    font-family: "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
}}
QFrame#Card {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_CARD};
    border-radius: 10px;
}}
QFrame#MetricTile {{
    background-color: #13161C;
    border: 1px solid #202530;
    border-radius: 8px;
}}
QLabel#SectionTitle {{
    color: {TEXT_SECONDARY};
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.8px;
}}
QLabel#MetricValue {{
    color: {TEXT_PRIMARY};
    font-family: "JetBrains Mono", "Ubuntu Mono", monospace;
    font-size: 16px;
    font-weight: 700;
}}
QLabel#MetricSub {{
    color: {TEXT_MUTED};
    font-family: "JetBrains Mono", "Ubuntu Mono", monospace;
    font-size: 10px;
}}
QLabel#Muted {{
    color: {TEXT_SECONDARY};
    font-size: 11px;
}}
QPushButton#SegBtn {{
    background-color: {BG_CONTROL};
    border: 1px solid {BORDER_CONTROL};
    border-radius: 7px;
    color: {TEXT_SECONDARY};
    padding: 6px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#SegBtn:hover {{
    background-color: {BG_CONTROL_HOVER};
    color: {TEXT_PRIMARY};
}}
QPushButton#SegBtn:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: #FFFFFF;
}}
QPushButton#DangerSegBtn {{
    background-color: {BG_CONTROL};
    border: 1px solid {BORDER_CONTROL};
    border-radius: 7px;
    color: {TEXT_SECONDARY};
    padding: 6px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#DangerSegBtn:hover {{
    background-color: {BG_CONTROL_HOVER};
    color: {TEXT_PRIMARY};
}}
QPushButton#DangerSegBtn:checked {{
    background-color: {COLOR_HOT};
    border-color: {COLOR_HOT};
    color: #FFFFFF;
}}
QPushButton#TogglePill {{
    background-color: {BG_CONTROL};
    border: 1px solid {BORDER_CONTROL};
    border-radius: 11px;
    color: {TEXT_SECONDARY};
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#TogglePill:hover {{
    background-color: {BG_CONTROL_HOVER};
    color: {TEXT_PRIMARY};
}}
QPushButton#TogglePill:checked {{
    background-color: rgba(59, 130, 246, 0.22);
    border-color: {ACCENT};
    color: #93C5FD;
}}
QPushButton#PresetBtn {{
    background-color: {BG_CONTROL};
    border: 1px solid {BORDER_CONTROL};
    border-radius: 7px;
    color: {TEXT_PRIMARY};
    padding: 5px 6px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#PresetBtn:hover {{
    background-color: {BG_CONTROL_HOVER};
    border-color: {ACCENT};
}}
QPushButton#GhostBtn {{
    background-color: transparent;
    border: none;
    color: {TEXT_SECONDARY};
    font-size: 11px;
    font-weight: 600;
    padding: 2px 4px;
    text-align: left;
}}
QPushButton#GhostBtn:hover {{
    color: {TEXT_PRIMARY};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {BG_CONTROL};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid {ACCENT};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}}
"""


def _temp_color(temp: int | None) -> str:
    if temp is None:
        return TEXT_MUTED
    if temp >= 86:
        return COLOR_HOT
    if temp >= 72:
        return COLOR_WARN
    return COLOR_OK


def _make_card() -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
    frame = QtWidgets.QFrame()
    frame.setObjectName("Card")
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    return frame, layout


def _seg_button(text: str, checkable: bool = True, danger: bool = False) -> QtWidgets.QPushButton:
    btn = QtWidgets.QPushButton(text)
    btn.setObjectName("DangerSegBtn" if danger else "SegBtn")
    btn.setCheckable(checkable)
    btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    btn.setFixedHeight(30)
    return btn


class VitalsCard(QtWidgets.QFrame):
    """Card 1: Compact 2x2 Live Vitals Strip."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        hdr = QtWidgets.QLabel("LIVE VITALS")
        hdr.setObjectName("SectionTitle")
        outer.addWidget(hdr)

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)

        cpu_tile, self.cpu_val, self.cpu_sub = self._tile("CPU", "-- °C", "Hot --°C · -- W")
        gpu_tile, self.gpu_val, self.gpu_sub = self._tile("GPU", "-- °C", "RTX 2060 · -- W")
        fan_tile, self.fan_val, self.fan_sub = self._tile("FANS", "-- / --", "RPM · Auto")
        pwr_tile, self.pwr_val, self.pwr_sub = self._tile("POWER", "--", "--")

        grid.addWidget(cpu_tile, 0, 0)
        grid.addWidget(gpu_tile, 0, 1)
        grid.addWidget(fan_tile, 1, 0)
        grid.addWidget(pwr_tile, 1, 1)
        outer.addLayout(grid)

    @staticmethod
    def _tile(label: str, val: str, sub: str) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel, QtWidgets.QLabel]:
        box = QtWidgets.QFrame()
        box.setObjectName("MetricTile")
        v = QtWidgets.QVBoxLayout(box)
        v.setContentsMargins(9, 6, 9, 6)
        v.setSpacing(1)
        lbl = QtWidgets.QLabel(label)
        lbl.setObjectName("SectionTitle")
        val_lbl = QtWidgets.QLabel(val)
        val_lbl.setObjectName("MetricValue")
        sub_lbl = QtWidgets.QLabel(sub)
        sub_lbl.setObjectName("MetricSub")
        v.addWidget(lbl)
        v.addWidget(val_lbl)
        v.addWidget(sub_lbl)
        return box, val_lbl, sub_lbl

    def update_vitals(self, snapshot: dict) -> None:
        sensors = snapshot.get("sensors") or {}
        gpu_data = snapshot.get("gpu") or {}
        ps = snapshot.get("power_source") or {}

        cpu_t = sensors.get("cpu_temp")
        hot_t = sensors.get("hot_core_temp")
        watt = snapshot.get("wattage")
        pl1 = snapshot.get("power_limit_w")

        self.cpu_val.setText(f"{cpu_t}°C" if cpu_t is not None else "-- °C")
        self.cpu_val.setStyleSheet(f"color: {_temp_color(cpu_t)};")
        hot_s = f"Hot {hot_t}°C" if hot_t is not None else "Hot --"
        w_s = f"{watt:.1f}W" if watt is not None else "--W"
        pl_s = f"/{pl1}W" if pl1 is not None else ""
        self.cpu_sub.setText(f"{hot_s} · {w_s}{pl_s}")

        gpu_t = gpu_data.get("temp")
        gpu_w = gpu_data.get("power_w")
        if gpu_data.get("suspended"):
            self.gpu_val.setText("D3cold")
            self.gpu_val.setStyleSheet(f"color: {TEXT_MUTED};")
            self.gpu_sub.setText("RTX 2060 · Sleeping")
        else:
            self.gpu_val.setText(f"{gpu_t}°C" if gpu_t is not None else "-- °C")
            self.gpu_val.setStyleSheet(f"color: {_temp_color(gpu_t)};")
            gw_s = f"{gpu_w:.1f}W" if gpu_w is not None else "--W"
            self.gpu_sub.setText(f"RTX 2060 · {gw_s}")

        fans = sensors.get("fans") or [None, None]
        f1 = f"{fans[0]}" if len(fans) > 0 and fans[0] is not None else "--"
        f2 = f"{fans[1]}" if len(fans) > 1 and fans[1] is not None else "--"
        max_f = snapshot.get("max_fan")
        self.fan_val.setText(f"{f1} / {f2}")
        self.fan_val.setStyleSheet(f"color: {COLOR_HOT if max_f else TEXT_PRIMARY};")
        self.fan_sub.setText("RPM · MAX 100%" if max_f else "RPM · Auto")

        on_ac = ps.get("on_ac")
        pct = ps.get("percent")
        status = ps.get("status") or ("AC" if on_ac else "Battery")
        rate = ps.get("rate_w")
        if on_ac:
            self.pwr_val.setText(f"AC · {pct}%" if pct is not None else "AC Power")
            self.pwr_val.setStyleSheet(f"color: {COLOR_OK};")
        else:
            self.pwr_val.setText(f"BAT · {pct}%" if pct is not None else "Battery")
            self.pwr_val.setStyleSheet(f"color: {COLOR_WARN};")
        rate_s = f" · {rate:.1f}W" if rate is not None else ""
        self.pwr_sub.setText(f"{status}{rate_s}")


class PerformanceCard(QtWidgets.QFrame):
    """Card 2: Power Mode, Fan Mode, CPU RAPL Watt Cap (25/35/45W), Thermal Guard."""

    profile_requested = QtCore.Signal(str)
    fan_mode_requested = QtCore.Signal(str)
    rapl_cap_requested = QtCore.Signal(int)
    guard_toggled = QtCore.Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        hdr = QtWidgets.QLabel("PERFORMANCE & COOLING")
        hdr.setObjectName("SectionTitle")
        layout.addWidget(hdr)

        # Row 1: Power Mode (Quiet / Balanced / Performance)
        mode_row = QtWidgets.QHBoxLayout()
        mode_row.setSpacing(6)
        self.mode_group = QtWidgets.QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.buttons: dict[str, QtWidgets.QPushButton] = {}
        for key, label, tip in (
            ("quiet", "Quiet", "Balanced profile + 25W CPU cap + Auto fan"),
            ("balanced", "Balanced", "OMEN Default balanced profile"),
            ("performance", "Performance", "OMEN Performance profile (AC required)"),
        ):
            btn = _seg_button(label)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, k=key: self.profile_requested.emit(k))
            self.mode_group.addButton(btn)
            self.buttons[key] = btn
            mode_row.addWidget(btn, 1)
        layout.addLayout(mode_row)

        # Row 2: Fan Control (Auto / Max)
        fan_row = QtWidgets.QHBoxLayout()
        fan_row.setSpacing(6)
        fan_lbl = QtWidgets.QLabel("Fans")
        fan_lbl.setObjectName("Muted")
        fan_lbl.setFixedWidth(68)
        fan_row.addWidget(fan_lbl)

        self.fan_group = QtWidgets.QButtonGroup(self)
        self.fan_group.setExclusive(True)
        self.btn_fan_auto = _seg_button("Auto")
        self.btn_fan_max = _seg_button("Max 100%", danger=True)
        self.btn_fan_auto.clicked.connect(lambda: self.fan_mode_requested.emit("auto"))
        self.btn_fan_max.clicked.connect(lambda: self.fan_mode_requested.emit("max"))
        self.fan_group.addButton(self.btn_fan_auto)
        self.fan_group.addButton(self.btn_fan_max)
        fan_row.addWidget(self.btn_fan_auto, 1)
        fan_row.addWidget(self.btn_fan_max, 1)
        layout.addLayout(fan_row)

        # Row 3: CPU RAPL Watt Cap (25W / 35W / 45W)
        rapl_row = QtWidgets.QHBoxLayout()
        rapl_row.setSpacing(6)
        rapl_lbl = QtWidgets.QLabel("CPU Cap")
        rapl_lbl.setObjectName("Muted")
        rapl_lbl.setFixedWidth(68)
        rapl_row.addWidget(rapl_lbl)

        self.rapl_group = QtWidgets.QButtonGroup(self)
        self.rapl_group.setExclusive(True)
        self.rapl_buttons: dict[int, QtWidgets.QPushButton] = {}
        for watts in (25, 35, 45):
            btn = _seg_button(f"{watts}W")
            btn.setToolTip(f"Set CPU RAPL PL1={watts}W / PL2={RAPL_TIERS[watts][1]}W")
            btn.clicked.connect(lambda _c=False, w=watts: self.rapl_cap_requested.emit(w))
            self.rapl_group.addButton(btn)
            self.rapl_buttons[watts] = btn
            rapl_row.addWidget(btn, 1)

        self.rapl_readout = QtWidgets.QLabel("--W")
        self.rapl_readout.setObjectName("MetricSub")
        self.rapl_readout.setFixedWidth(36)
        self.rapl_readout.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        rapl_row.addWidget(self.rapl_readout)
        layout.addLayout(rapl_row)

        # Row 4: Thermal Guard toggle
        guard_row = QtWidgets.QHBoxLayout()
        guard_row.setSpacing(8)
        guard_info = QtWidgets.QVBoxLayout()
        guard_info.setSpacing(1)
        g_title = QtWidgets.QLabel("Thermal Guard")
        g_title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: 600; font-size: 12px;")
        self.guard_sub = QtWidgets.QLabel("Auto RAPL trim >=86°C & fan safety")
        self.guard_sub.setObjectName("MetricSub")
        guard_info.addWidget(g_title)
        guard_info.addWidget(self.guard_sub)
        guard_row.addLayout(guard_info, 1)

        self.guard_btn = QtWidgets.QPushButton("OFF")
        self.guard_btn.setObjectName("TogglePill")
        self.guard_btn.setCheckable(True)
        self.guard_btn.setFixedWidth(64)
        self.guard_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.guard_btn.toggled.connect(self._on_guard_toggled)
        guard_row.addWidget(self.guard_btn)
        layout.addLayout(guard_row)

    def _on_guard_toggled(self, checked: bool) -> None:
        self.guard_btn.setText("ON" if checked else "OFF")
        self.guard_sub.setText(
            "Active · RAPL trim >=86°C & fan safety" if checked else "Off — manual thermal control"
        )
        self.guard_toggled.emit(checked)

    def set_active_profile(self, mode: str | None) -> None:
        key = "balanced" if mode in ("low-power", None) else ("performance" if mode == "max" else mode)
        if key in self.buttons:
            self.buttons[key].blockSignals(True)
            self.buttons[key].setChecked(True)
            self.buttons[key].blockSignals(False)

    def set_fan_state(self, max_fan: bool | None) -> None:
        if max_fan is None:
            return
        self.btn_fan_auto.blockSignals(True)
        self.btn_fan_max.blockSignals(True)
        self.btn_fan_max.setChecked(bool(max_fan))
        self.btn_fan_auto.setChecked(not bool(max_fan))
        self.btn_fan_auto.blockSignals(False)
        self.btn_fan_max.blockSignals(False)

    def set_rapl_limit(self, pl1_w: int | None) -> None:
        self.rapl_readout.setText(f"{pl1_w}W" if pl1_w is not None else "--W")
        if pl1_w in self.rapl_buttons:
            self.rapl_buttons[pl1_w].blockSignals(True)
            self.rapl_buttons[pl1_w].setChecked(True)
            self.rapl_buttons[pl1_w].blockSignals(False)

    def set_guard_state(self, enabled: bool) -> None:
        self.guard_btn.blockSignals(True)
        self.guard_btn.setChecked(bool(enabled))
        self.guard_btn.setText("ON" if enabled else "OFF")
        self.guard_sub.setText(
            "Active · RAPL trim >=86°C & fan safety" if enabled else "Off — manual thermal control"
        )
        self.guard_btn.blockSignals(False)


class KeyboardCard(QtWidgets.QFrame):
    """Card 3: 4-Zone Keyboard control with Master ON/OFF, brightness, 5 presets, per-zone picker."""

    power_toggled = QtCore.Signal()
    brightness_changed = QtCore.Signal(int)
    preset_selected = QtCore.Signal(str)
    zone_color_picked = QtCore.Signal(str, tuple)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Header + Master ON/OFF
        hdr_row = QtWidgets.QHBoxLayout()
        hdr = QtWidgets.QLabel("4-ZONE KEYBOARD")
        hdr.setObjectName("SectionTitle")
        hdr_row.addWidget(hdr)
        hdr_row.addStretch()

        self.power_button = QtWidgets.QPushButton("ON")
        self.power_button.setObjectName("TogglePill")
        self.power_button.setCheckable(True)
        self.power_button.setFixedWidth(72)
        self.power_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.power_button.clicked.connect(lambda: self.power_toggled.emit())
        hdr_row.addWidget(self.power_button)
        layout.addLayout(hdr_row)

        # Brightness row
        br_row = QtWidgets.QHBoxLayout()
        br_row.setSpacing(8)
        br_lbl = QtWidgets.QLabel("Brightness")
        br_lbl.setObjectName("Muted")
        br_lbl.setFixedWidth(68)
        br_row.addWidget(br_lbl)

        self.brightness_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setValue(100)
        self.brightness_slider.valueChanged.connect(self._on_slider_changed)
        br_row.addWidget(self.brightness_slider, 1)

        self.brightness_val = QtWidgets.QLabel("100%")
        self.brightness_val.setObjectName("MetricSub")
        self.brightness_val.setFixedWidth(36)
        self.brightness_val.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        br_row.addWidget(self.brightness_val)
        layout.addLayout(br_row)

        # 5 1-Click Presets
        preset_row = QtWidgets.QHBoxLayout()
        preset_row.setSpacing(5)
        self.preset_buttons: dict[str, QtWidgets.QPushButton] = {}
        for key, label, swatch in KB_PRESETS:
            btn = QtWidgets.QPushButton(f"● {label}")
            btn.setObjectName("PresetBtn")
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.setStyleSheet(f"QPushButton#PresetBtn {{ color: {TEXT_PRIMARY}; }}")
            btn.clicked.connect(lambda _c=False, k=key: self.preset_selected.emit(k))
            # Tinted small icon dot
            pix = QtGui.QPixmap(8, 8)
            pix.fill(QtCore.Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            p.setBrush(QtGui.QColor(swatch))
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.drawEllipse(0, 0, 8, 8)
            p.end()
            btn.setText(label)
            btn.setIcon(QtGui.QIcon(pix))
            btn.setIconSize(QtCore.QSize(8, 8))
            self.preset_buttons[key] = btn
            preset_row.addWidget(btn, 1)
        layout.addLayout(preset_row)

        # Collapsible Per-Zone Color Picker
        self.zones_toggle = QtWidgets.QPushButton("Per-Zone Colors  ▸")
        self.zones_toggle.setObjectName("GhostBtn")
        self.zones_toggle.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.zones_toggle.clicked.connect(self._toggle_zones)
        layout.addWidget(self.zones_toggle)

        self.zones_container = QtWidgets.QWidget()
        self.zones_container.setVisible(False)
        z_row = QtWidgets.QHBoxLayout(self.zones_container)
        z_row.setContentsMargins(0, 2, 0, 0)
        z_row.setSpacing(6)
        self.zone_buttons: dict[str, QtWidgets.QPushButton] = {}
        for zone in hw.ZONES:
            short = {"left": "Left", "wasd": "WASD", "center": "Centre", "right": "Right"}[zone]
            zbtn = QtWidgets.QPushButton(short)
            zbtn.setObjectName("PresetBtn")
            zbtn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            zbtn.setFixedHeight(28)
            zbtn.clicked.connect(lambda _c=False, z=zone: self._pick_zone_color(z))
            self.zone_buttons[zone] = zbtn
            z_row.addWidget(zbtn, 1)
        layout.addWidget(self.zones_container)

    def _toggle_zones(self) -> None:
        show = self.zones_container.isHidden()
        self.zones_container.setVisible(show)
        self.zones_toggle.setText("Per-Zone Colors  ▾" if show else "Per-Zone Colors  ▸")

    def _on_slider_changed(self, value: int) -> None:
        self.brightness_val.setText(f"{value}%")
        self.brightness_changed.emit(value)

    def _pick_zone_color(self, zone: str) -> None:
        cur = hw.zone_colour(zone)
        initial = QtGui.QColor(*cur) if cur else QtGui.QColor(ACCENT)
        chosen = QtWidgets.QColorDialog.getColor(initial, self, f"Pick colour — {hw.ZONE_TITLES.get(zone, zone)}")
        if chosen.isValid():
            rgb = (chosen.red(), chosen.green(), chosen.blue())
            self._update_zone_swatch(zone, rgb)
            self.zone_color_picked.emit(zone, rgb)

    def _update_zone_swatch(self, zone: str, rgb: tuple[int, int, int]) -> None:
        btn = self.zone_buttons.get(zone)
        if not btn:
            return
        pix = QtGui.QPixmap(10, 10)
        pix.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setBrush(QtGui.QColor(*rgb))
        p.setPen(QtGui.QPen(QtGui.QColor("#4B5563"), 1))
        p.drawRoundedRect(0, 0, 9, 9, 2, 2)
        p.end()
        btn.setIcon(QtGui.QIcon(pix))
        btn.setIconSize(QtCore.QSize(10, 10))

    def sync_from_hw(self, is_off: bool, brightness_pct: int, zone_colors: dict[str, tuple[int, int, int]]) -> None:
        self.power_button.blockSignals(True)
        self.power_button.setChecked(not is_off)
        self.power_button.setText("OFF" if is_off else "ON")
        self.power_button.blockSignals(False)

        self.brightness_slider.blockSignals(True)
        self.brightness_slider.setValue(0 if is_off else brightness_pct)
        self.brightness_val.setText(f"{0 if is_off else brightness_pct}%")
        self.brightness_slider.blockSignals(False)

        for zone, rgb in zone_colors.items():
            self._update_zone_swatch(zone, rgb)


class FooterCard(QtWidgets.QFrame):
    """Card 4: Compact Footer (Autostart, PipeWire Limiter, Driver status)."""

    autostart_toggled = QtCore.Signal(bool)
    limiter_toggled = QtCore.Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)

        self.btn_autostart = QtWidgets.QPushButton("Autostart")
        self.btn_autostart.setObjectName("TogglePill")
        self.btn_autostart.setCheckable(True)
        self.btn_autostart.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_autostart.setToolTip("Start MyOmen in system tray on login (systemd user service)")
        self.btn_autostart.toggled.connect(self.autostart_toggled.emit)
        row.addWidget(self.btn_autostart)

        self.btn_limiter = QtWidgets.QPushButton("PW Limiter")
        self.btn_limiter.setObjectName("TogglePill")
        self.btn_limiter.setCheckable(True)
        self.btn_limiter.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_limiter.setToolTip("Toggle PipeWire -1.0 dBFS speaker safety limiter")
        self.btn_limiter.toggled.connect(self.limiter_toggled.emit)
        row.addWidget(self.btn_limiter)

        row.addStretch()

        self.driver_badge = QtWidgets.QLabel("● Driver OK")
        self.driver_badge.setObjectName("MetricSub")
        row.addWidget(self.driver_badge)

    def set_autostart(self, enabled: bool) -> None:
        self.btn_autostart.blockSignals(True)
        self.btn_autostart.setChecked(bool(enabled))
        self.btn_autostart.blockSignals(False)

    def set_limiter(self, enabled: bool) -> None:
        self.btn_limiter.blockSignals(True)
        self.btn_limiter.setChecked(bool(enabled))
        self.btn_limiter.blockSignals(False)

    def set_driver_status(self, ok: bool, problems: list[str]) -> None:
        if ok:
            self.driver_badge.setText("● Driver OK")
            self.driver_badge.setStyleSheet(f"color: {COLOR_OK}; font-weight: 700;")
            self.driver_badge.setToolTip("hp-wmi patched driver active (Board 8746)")
        else:
            self.driver_badge.setText("▲ Driver Issue")
            self.driver_badge.setStyleSheet(f"color: {COLOR_WARN}; font-weight: 700;")
            self.driver_badge.setToolTip("\n".join(problems) or "Driver check reported an issue")


class ControlCenter(QtWidgets.QWidget):
    """Single-window G-Helper-style MyOmen v2 root view."""

    hide_requested = QtCore.Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Root")

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(9)

        # Compact Header
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(8)
        title = QtWidgets.QLabel("◆  MyOmen")
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 15px; font-weight: 800; letter-spacing: 0.4px;")
        hdr.addWidget(title)

        board_pill = QtWidgets.QLabel(f"Board {hw.board() or hw.BOARD}")
        board_pill.setStyleSheet(
            f"color: {TEXT_MUTED}; background-color: {BG_CARD}; border: 1px solid {BORDER_CARD}; "
            "border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 600;"
        )
        hdr.addWidget(board_pill)
        hdr.addStretch()

        self.status_msg = QtWidgets.QLabel("")
        self.status_msg.setObjectName("MetricSub")
        hdr.addWidget(self.status_msg)

        btn_tray = QtWidgets.QPushButton("Hide")
        btn_tray.setObjectName("GhostBtn")
        btn_tray.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_tray.setToolTip("Minimize to system tray")
        btn_tray.clicked.connect(self.hide_requested.emit)
        hdr.addWidget(btn_tray)
        root.addLayout(hdr)

        # The 4 Real Cards
        self.vitals = VitalsCard()
        self.perf = PerformanceCard()
        self.keyboard = KeyboardCard()
        self.footer = FooterCard()

        root.addWidget(self.vitals)
        root.addWidget(self.perf)
        root.addWidget(self.keyboard)
        root.addStretch()
        root.addWidget(self.footer)
