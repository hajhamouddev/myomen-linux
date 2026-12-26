"""Scheduler for MyOmen — Time-based profile switching and automation rules."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, asdict
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Optional

from PySide6 import QtCore


@dataclass
class ScheduleRule:
    """A single scheduling rule."""
    id: str
    name: str
    enabled: bool
    # Time
    start_time: str  # HH:MM
    end_time: str    # HH:MM
    days: list[int]  # 0=Mon ... 6=Sun
    # Actions
    profile: str     # Profile name to apply
    # Conditions
    on_ac_only: bool = False
    battery_below: Optional[int] = None  # Only apply if battery below %
    # Metadata
    created: str = ""
    last_triggered: str = ""


class Scheduler(QtCore.QObject):
    """Time-based profile scheduler with automation rules."""

    rule_triggered = QtCore.Signal(str, str)  # rule_id, profile_name
    error_occurred = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._rules: list[ScheduleRule] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._last_check = 0
        self._config_path = Path.home() / ".config" / "myomen" / "scheduler.json"

    # -------------------------------------------------------------------- init

    def initialize(self) -> Optional[str]:
        """Load rules from config."""
        self._load_rules()
        return None

    def _load_rules(self):
        if self._config_path.exists():
            try:
                data = json.loads(self._config_path.read_text())
                self._rules = [ScheduleRule(**r) for r in data]
            except Exception:
                self._rules = []

    def _save_rules(self):
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(json.dumps([asdict(r) for r in self._rules], indent=2))

    # -------------------------------------------------------------------- rule management

    def add_rule(self, rule: ScheduleRule) -> str:
        self._rules.append(rule)
        self._save_rules()
        return rule.id

    def remove_rule(self, rule_id: str) -> bool:
        for i, r in enumerate(self._rules):
            if r.id == rule_id:
                self._rules.pop(i)
                self._save_rules()
                return True
        return False

    def update_rule(self, rule: ScheduleRule) -> bool:
        for i, r in enumerate(self._rules):
            if r.id == rule.id:
                self._rules[i] = rule
                self._save_rules()
                return True
        return False

    def get_rules(self) -> list[ScheduleRule]:
        return self._rules.copy()

    def toggle_rule(self, rule_id: str, enabled: bool) -> bool:
        for r in self._rules:
            if r.id == rule_id:
                r.enabled = enabled
                self._save_rules()
                return True
        return False

    # -------------------------------------------------------------------- scheduler loop

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def _run_loop(self):
        while self._running:
            self._check_rules()
            time.sleep(30)  # Check every 30 seconds

    def _check_rules(self):
        now = datetime.now()
        current_time = now.time()
        current_day = now.weekday()  # 0=Mon

        for rule in self._rules:
            if not rule.enabled:
                continue

            # Check day
            if current_day not in rule.days:
                continue

            # Check time window
            start = dtime.fromisoformat(rule.start_time)
            end = dtime.fromisoformat(rule.end_time)

            in_window = False
            if start <= end:
                in_window = start <= current_time < end
            else:  # Overnight window
                in_window = current_time >= start or current_time < end

            if not in_window:
                continue

            # Check conditions
            if rule.on_ac_only:
                from . import hw
                if not hw.ac_online():
                    continue

            if rule.battery_below is not None:
                from . import hw
                ps = hw.power_source()
                pct = ps.get("percent")
                if pct is None or pct >= rule.battery_below:
                    continue

            # Check if already triggered recently (avoid re-triggering every 30s)
            if rule.last_triggered:
                try:
                    last = datetime.fromisoformat(rule.last_triggered)
                    if (now - last).total_seconds() < 300:  # 5 min cooldown
                        continue
                except Exception:
                    pass

            # Trigger!
            self._trigger_rule(rule, now)

    def _trigger_rule(self, rule: ScheduleRule, now: datetime):
        """Apply the rule's profile."""
        from . import state
        profile = state.get(rule.profile)
        if profile:
            for problem in state.apply(profile):
                self.error_occurred.emit(problem)
            rule.last_triggered = now.isoformat()
            self._save_rules()
            self.rule_triggered.emit(rule.id, rule.profile)
        else:
            self.error_occurred.emit(f"Profile '{rule.profile}' not found for rule '{rule.name}'")


# Global instance
_scheduler: Optional[Scheduler] = None


def scheduler() -> Scheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = Scheduler()
    return _scheduler


def initialize() -> Optional[str]:
    return scheduler().initialize()
