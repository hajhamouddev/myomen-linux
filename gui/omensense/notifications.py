"""System Notifications for MyOmen — Desktop notifications for thermal events, profile changes, etc."""

from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtWidgets


class NotificationManager(QtCore.QObject):
    """Desktop notifications via QSystemTrayIcon and native notifications."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._enabled = False
        self._categories = {
            "thermal": False,
            "profile": False,
            "battery": False,
            "audio": False,
            "system": False,
        }

    # -------------------------------------------------------------------- config

    def set_enabled(self, enabled: bool):
        self._enabled = enabled

    def is_enabled(self) -> bool:
        return self._enabled

    def set_category_enabled(self, category: str, enabled: bool):
        if category in self._categories:
            self._categories[category] = enabled

    def is_category_enabled(self, category: str) -> bool:
        return self._categories.get(category, False)

    # -------------------------------------------------------------------- notifications

    def notify(self, title: str, message: str, category: str = "system",
               icon: str = "", urgency: str = "normal", timeout: int = 5000):
        """Show a notification."""
        if not self._enabled or not self._categories.get(category, False):
            return

        # Try system tray first
        tray = self._get_tray()
        if tray and tray.isSystemTrayAvailable():
            tray.showMessage(title, message, self._icon_for_category(category), timeout)
            return

        # Fallback to native notification (libnotify)
        self._native_notify(title, message, icon, urgency, timeout)

    def _get_tray(self) -> Optional[QtWidgets.QSystemTrayIcon]:
        app = QtWidgets.QApplication.instance()
        if app:
            for widget in app.topLevelWidgets():
                if hasattr(widget, 'tray') and widget.tray:
                    return widget.tray
        return None

    def _icon_for_category(self, category: str) -> QtWidgets.QSystemTrayIcon.MessageIcon:
        if category in ("thermal", "system"):
            return QtWidgets.QSystemTrayIcon.MessageIcon.Warning
        elif category == "profile":
            return QtWidgets.QSystemTrayIcon.MessageIcon.Information
        else:
            return QtWidgets.QSystemTrayIcon.MessageIcon.Information

    def _native_notify(self, title: str, message: str, icon: str, urgency: str, timeout: int):
        """Send notification via notify-send (libnotify)."""
        try:
            cmd = ["notify-send"]
            if urgency == "critical":
                cmd += ["-u", "critical"]
            elif urgency == "low":
                cmd += ["-u", "low"]
            if icon:
                cmd += ["-i", icon]
            cmd += ["-t", str(timeout), title, message]
            import subprocess
            subprocess.run(cmd, capture_output=True, timeout=5)
        except Exception:
            pass

    # -------------------------------------------------------------------- convenience methods

    def thermal_warning(self, component: str, temp: int, threshold: int):
        self.notify(
            "⚠ Thermal Warning",
            f"{component} reached {temp}°C (threshold: {threshold}°C)",
            category="thermal",
            urgency="critical"
        )

    def thermal_critical(self, component: str, temp: int):
        self.notify(
            "🔥 Critical Temperature",
            f"{component} at {temp}°C — throttling imminent!",
            category="thermal",
            urgency="critical"
        )

    def profile_changed(self, profile: str, trigger: str = "manual"):
        self.notify(
            "⚡ Profile Changed",
            f"Switched to {profile} ({trigger})",
            category="profile"
        )

    def battery_low(self, percent: int):
        self.notify(
            "🔋 Battery Low",
            f"Battery at {percent}% — consider connecting charger",
            category="battery",
            urgency="critical" if percent < 15 else "normal"
        )

    def battery_charged(self, limit: int):
        self.notify(
            "🔋 Charge Limit Reached",
            f"Battery charged to {limit}% limit",
            category="battery"
        )

    def fan_max(self):
        self.notify(
            "💨 Max Fans Engaged",
            "Fans running at maximum speed for cooling",
            category="thermal"
        )

    def scheduler_triggered(self, rule_name: str, profile: str):
        self.notify(
            "⏰ Scheduled Profile",
            f"'{rule_name}' activated {profile} profile",
            category="profile"
        )

    def audio_output_changed(self, device: str):
        self.notify(
            "🔊 Audio Output",
            f"Switched to {device}",
            category="audio"
        )

    def driver_issue(self, component: str, issue: str):
        self.notify(
            f"⚠ {component} Issue",
            issue,
            category="system",
            urgency="critical"
        )


# Global instance
_notification_manager: Optional[NotificationManager] = None


def notification_manager() -> NotificationManager:
    global _notification_manager
    if _notification_manager is None:
        _notification_manager = NotificationManager()
    return _notification_manager
