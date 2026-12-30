"""Smart mode: choose the power mode from temperature.

This laptop has no fan duty to set. HP's own software reports
IsSwFanControlSupport=False here, and the firmware's manual-fan handler is one
HP never uses on this board, so under the project rule it stays untouched. What
is left to steer the fans with is the three platform modes (and max fan, once
it has been observed from HP's software). So the closest thing to a fan curve
this machine can honestly offer is a governor over the modes.

It is deliberately slow. Every mode change is a firmware write that also
retunes the GPU power limit and raises a WMI event, and a mode-write loop is
exactly what went wrong once already on this board (
event 0x1B). So a change needs the temperature to be past its threshold by the
hysteresis margin, and at least DWELL_S seconds after the previous change.
That caps it at one firmware write a minute, far below anything HP's own
software does.

It needs this process alive, so stopping it - cleanly or on a signal - puts
back the mode that was set before it started.
"""

from __future__ import annotations

import math
import shutil
import subprocess

from . import hw

#: Seconds a mode must hold before the governor may change it again.
DWELL_S = 60.0
#: Degrees past a threshold before it counts, each way.
HYSTERESIS = 4

DEFAULTS = {"cool_below": 55, "performance_above": 80}


class SmartMode:
    def __init__(self, cool_below: int = DEFAULTS["cool_below"],
                 performance_above: int = DEFAULTS["performance_above"]):
        self.cool_below = cool_below
        self.performance_above = performance_above
        self.enabled = False
        self._restore: str | None = None
        self._last_change = 0.0
        self.current: str | None = None

    # ------------------------------------------------------------- control

    def start(self, now: float) -> str | None:
        if self.enabled:
            return None
        if not hw.profile_path():
            return "No platform profile - is the patched hp-wmi loaded?"
        self._restore = hw.profile()
        self.current = self._restore
        # Allow the first decision immediately; the dwell starts from it.
        self._last_change = now - DWELL_S
        self.enabled = True
        return None

    def stop(self) -> str | None:
        """Put back the mode that was set before. Safe to call twice."""
        if not self.enabled:
            return None
        self.enabled = False
        restore, self._restore = self._restore, None
        if restore and restore != hw.profile():
            return hw.set_profile(restore)
        return None

    # ---------------------------------------------------------------- tick

    def wanted(self, temperature, on_ac) -> str:
        """The mode this temperature calls for, with hysteresis around `current`."""
        current = self.current or "balanced"
        if temperature is None:
            return current
        perf_ok = on_ac is not False           # unknown counts as allowed
        if current == "performance":
            if temperature < self.performance_above - HYSTERESIS or not perf_ok:
                return "balanced"
            return current
        if current == "low-power":
            if temperature > self.cool_below + HYSTERESIS:
                return "performance" if (perf_ok and temperature >= self.performance_above) else "balanced"
            return current
        # balanced, or anything else
        if perf_ok and temperature >= self.performance_above:
            return "performance"
        if temperature <= self.cool_below - HYSTERESIS:
            return "balanced"   # by design: never below Balanced
        return "balanced"

    def tick(self, temperature, on_ac, now: float) -> str | None:
        """One step. Returns an error message, or None."""
        if not self.enabled:
            return None
        # Someone else changed the mode (the tray, Plasma's slider): follow it
        # rather than fighting, and let the dwell run from there.
        actual = hw.profile()
        if actual and actual != self.current:
            self.current = actual
            self._last_change = now
            return None
        target = self.wanted(temperature, on_ac)
        if target == self.current or now - self._last_change < DWELL_S:
            return None
        if target not in hw.profile_choices():
            return None
        error = hw.set_profile(target)
        if not error:
            self.current = target
            self._last_change = now
        return error

    # --------------------------------------------------------------- state

    def as_dict(self) -> dict:
        return {"cool_below": self.cool_below,
                "performance_above": self.performance_above}

    def load(self, data: dict):
        for key in DEFAULTS:
            if isinstance(data.get(key), int):
                setattr(self, key, data[key])


# ------------------------------------------------------------- Baby Smart

#: Autopilot tuning. Fans on this hardware are Max-or-Auto only, so the only
#: fine lever is the platform profile; everything below exists to change it
#: rarely and only for sustained heat, never for a turbo burst.
EMA_TAU_S = 12.0            # decision temperature = EWMA of max(CPU, GPU)
UP_HOLD_S = {"low-power": 6.0, "balanced": 15.0}   # sustained time before stepping up one tier
MIN_DWELL_UP_S = 20.0       # minimum time in a tier before stepping up again
EMERGENCY_TEMP = 90.0       # smoothed temp that skips the up-hold wait
SPIKE_FASTPATH_MIN = 75.0   # a fast rise only shortens the wait above this smoothed temp
UP_THRESH = (58.0, 80.0, 92.0)     # low->bal, bal->perf, perf->max
DOWN_GAP = 4.0              # step-down thresholds sit this far below the step-up ones
MAX_HOLD_S = 20.0           # smoothed temp must stay >= UP_THRESH[2] this long to engage Max
# Safety net (2026-11-13): this board hit 97 C and hard-froze twice while the ladder was still waiting.
# Fans go to 100% on ONE dangerous reading or sustained heat, in any tier, and stay on until it has cooled for a while.
FAN_ON_RAW = 93.0           # this hot for FAN_ON_RAW_HOLD_S: fans to 100%
FAN_ON_RAW_HOLD_S = 3.0     # one-core turbo blips (95+ C for a second at idle) must not start the fans
FAN_ON_TEMP = 85.0          # or this hot (raw)... (owner 2026-11-13: 85 C and 10 s or less)
FAN_ON_HOLD_S = 8.0         # ...for this long, so a 2 s turbo burst does not start the fans
FAN_OFF_EMA = 76.0          # (2026-12-23: was 70, below this laptop's normal 72 C, so the fans never came back) back to Auto only below this (smoothed)...
FAN_OFF_HOLD_S = 45.0       # ...for this long, so the fans never flap
MANUAL_AUTO_HOLD_S = 600.0  # when user explicitly clicks Auto Fan, pause fan-boost for 10 min (power guard still active)
MANUAL_AUTO_EMERGENCY_RAW = 97.0  # only override manual Auto if raw temp hits >=97 C...
MANUAL_AUTO_EMERGENCY_HOLD_S = 6.0  # ...sustained for 6 s (true thermal-shutdown protection)
# Power guard (2026-12-08): turbo stays on for full speed, but this cooler reaches 97 C in under 5 s
# at the factory limits. Factory limits stay (owner 2026-12-08); ONE hot reading caps power until it has cooled,
# then the exact limits the firmware had are put back.
GUARD_ON_RAW = 88.0         # a single raw reading this hot caps the power
GUARD_CAP_W = 25            # PL1 = PL2 = this while capped (measured 84-89 C with 12 threads)
GUARD_OFF_EMA = 72.0        # back to factory limits only below this (smoothed)...
GUARD_OFF_HOLD_S = 30.0     # ...for this long
FACTORY_PL_W = (45, 107)    # fallback if the limits could not be read before capping


class AutoFanBoost:
    """Bounded heat protection for Auto Fan mode so fans cannot stay stuck on Max.

    Engages Max only after >= 95 C is held for 10 s; returns to Auto once below 85 C
    for 15 s, and always releases after 3 minutes followed by a 2 minute rest.
    """

    ON_C, ON_HOLD_S = 95.0, 10.0
    OFF_C, OFF_HOLD_S = 85.0, 15.0
    MAX_RUN_S, REST_S = 180.0, 120.0

    def __init__(self, rest_until: float = 0.0):
        self.on = False
        self._since: float | None = None   # start of the current hot (off) or cool (on) stretch
        self._started = 0.0
        self._rest_until = rest_until

    def step(self, temp: float | None, now: float) -> bool:
        """Return True while the fans should run at Max."""
        if self.on and (temp is None or now - self._started >= self.MAX_RUN_S):
            self.on, self._since, self._rest_until = False, None, now + self.REST_S
        if temp is None or now < self._rest_until:
            self._since = None
            return self.on
        waiting = temp < self.OFF_C if self.on else temp >= self.ON_C
        if not waiting:
            self._since = None
        elif self._since is None:
            self._since = now
        elif now - self._since >= (self.OFF_HOLD_S if self.on else self.ON_HOLD_S):
            self.on, self._since, self._started = not self.on, None, now
        return self.on


class BabySmartGovernor:
    """Zero-overhead autonomous cooling governor ('Omen Autopilot') for MyOmen.

    Synchronously evaluated on periodic telemetry ticks without extra threads or loops.
    Dual-sensor effective temperature: T_target = max(T_CPU, T_GPU).
    Profile ladder: low-power < balanced < performance < max.

    Decision temperature is an EWMA (tau 12 s) of max(T_CPU, T_GPU), so turbo
    bursts do not move the ladder.

    Thresholds (smoothed; each step-down threshold is 4°C below its step-up one):
    - Heat never raises the mode above Balanced; the fans and the watt limit answer it (2026-12-23).

    Behaviour:
    - Step-up is ONE tier at a time and only after the heat is sustained
      (6 s from Cool, 15 s from Balanced), with a 20 s minimum dwell between
      changes. A fast rise above 75°C only shortens the wait to 3 s; smoothed
      >= 90°C skips the dwell. Max can never be reached by a spike.
    - Step-down holds the lower reading for 60 s, then a 20 s rebound grace.
    - Performance/Max are AC-only; on battery the governor backs off at once.
    - Leaving Max sets fans back to Auto (pwm1_enable = 2).
    """

    LADDER = ("low-power", "balanced", "performance", "max")

    def __init__(self, hold_time_s: float = 60.0):
        self.enabled = False
        self.current: str | None = None
        self._restore_profile: str | None = None
        self._restore_max_fan: bool | None = None

        # State caching to minimize hardware/WMI writes
        self._last_applied_profile: str | None = None

        # Rate of rise tracking using scalar variables only
        self._t0: float = 0.0
        self._temp0: float | None = None
        self._t1: float = 0.0
        self._temp1: float | None = None
        self._t2: float = 0.0
        self._temp2: float | None = None

        # 10-Second Max Mode Debounce Counter
        self._sustained_90_ticks: int = 0

        # Thermal rebound grace period (timestamp until which spike detection is ignored)
        self._rebound_until: float = 0.0

        # Asymmetric hysteresis: downshift hold (minimum 60-second dwell buffer before spin-down)
        self._pending_downshift: str | None = None
        self._downshift_deadline: float = 0.0
        self._hold_time_s: float = float(hold_time_s)

        # Smoothing / step-up confirmation state
        self._ema: float | None = None
        self._ema_t: float = 0.0
        self._up_since: float | None = None
        self._hot_since: float | None = None
        self._last_change: float = -1e9
        self._fan_boost: bool = False
        self._fan_cool_since: float | None = None
        self._fan_hot_since: float | None = None
        self._fan_raw_since: float | None = None
        self._manual_auto_until: float = 0.0
        self._manual_emerg_since: float | None = None
        self._power_capped: bool = False
        self._guard_cool_since: float | None = None
        self._saved_pl: tuple[int, int] | None = None   # limits before Autopilot touched anything; restored on stop
        self._pl_written: bool = False                  # Autopilot changed the CPU limits (cap or context trim)
        self.ceiling: tuple[int, int] | None = None   # CPU limit picked by hand; the autopilot never goes above it
        self.auto_fan_locked: bool = False            # True when AutoFanBoost owns Auto Fan heat protection

    @staticmethod
    def effective_temp(cpu_temp: float | None, gpu_temp: float | None) -> float | None:
        """Effective temperature: max(T_CPU, T_GPU)."""
        candidates = [t for t in (cpu_temp, gpu_temp) if t is not None]
        return max(candidates) if candidates else None

    @staticmethod
    def profile_for_temp(temp: float) -> str:
        """Profile Decision Matrix:
        T < 58°C             --> Cool Mode (low-power)
        58°C <= T < 80°C     --> Balanced Mode (balanced)
        80°C <= T < 90°C     --> Performance Mode (performance)
        T >= 90°C            --> Max Overdrive (max)
        """
        if temp < 58.0:
            return "balanced"   # by design: never below Balanced
        if temp < 80.0:
            return "balanced"
        if temp < 90.0:
            return "performance"
        return "max"

    def start(self, now: float) -> str | None:
        """Engage governor and save previous manual profile."""
        if self.enabled:
            return None
        if not hw.profile_path():
            return "No platform profile - is the patched hp-wmi loaded?"
        self._restore_profile = hw.profile()
        # A max fan found on start was left behind by a crash or restart: adopt it, so the cool-down releases it.
        self._restore_max_fan = False
        self.current = self._restore_profile or "balanced"
        self._last_applied_profile = self.current

        # Reset rate-of-rise tracking scalars
        self._t0, self._temp0 = 0.0, None
        self._t1, self._temp1 = 0.0, None
        self._t2, self._temp2 = 0.0, None

        self._sustained_90_ticks = 0
        self._rebound_until = 0.0
        self._pending_downshift = None
        self._downshift_deadline = 0.0
        self._ema = None
        self._up_since = None
        self._hot_since = None
        self._last_change = -1e9
        self._fan_boost = hw.max_fan() is True
        self._fan_cool_since = None
        self._fan_hot_since = None
        self._fan_raw_since = None
        self._manual_auto_until = 0.0
        self._manual_emerg_since = None
        self._power_capped = False
        self._guard_cool_since = None
        self._saved_pl = hw.power_limits_w()
        self._pl_written = False
        self.enabled = True
        return None

    def stop(self) -> str | None:
        """Instantly stop automation, detach governor logic, and restore user's manual profile."""
        if not self.enabled:
            return None
        self.enabled = False
        prev = self.current
        restore_profile = self._restore_profile
        restore_max_fan = self._restore_max_fan
        self._restore_profile = None
        self._restore_max_fan = None
        self._fan_boost = False
        self._fan_cool_since = None
        self._fan_hot_since = None
        self._manual_auto_until = 0.0
        self._manual_emerg_since = None
        self.current = None
        self._pending_downshift = None
        self._sustained_90_ticks = 0
        self._rebound_until = 0.0

        errors = []
        if self._pl_written or self._power_capped:
            self._power_capped = False
            self._pl_written = False
            wanted_pl = self._saved_pl or FACTORY_PL_W
            if hw.power_limits_w() != wanted_pl:
                err_pl = hw.set_power_limits_w(*wanted_pl)
                if err_pl:
                    errors.append(err_pl)
        # Explicit Fan Restoration if stopped from Max mode
        if prev == "max":
            err_fan = hw.set_max_fan(False)
            if err_fan:
                errors.append(err_fan)
        elif restore_max_fan is not None and restore_max_fan != hw.max_fan():
            err_fan = hw.set_max_fan(restore_max_fan)
            if err_fan:
                errors.append(err_fan)

        if restore_profile and restore_profile != hw.profile():
            err_prof = hw.set_profile(restore_profile)
            if err_prof:
                errors.append(err_prof)
        return "; ".join(errors) if errors else None

    def reset_state(self):
        """Reset thermal hysteresis tracking scalars and rate-of-rise buffers on wake."""
        self._t0, self._temp0 = 0.0, None
        self._t1, self._temp1 = 0.0, None
        self._t2, self._temp2 = 0.0, None
        self._sustained_90_ticks = 0
        self._rebound_until = 0.0
        self._pending_downshift = None
        self._downshift_deadline = 0.0
        self._ema = None
        self._up_since = None
        self._hot_since = None
        self._last_change = -1e9
        self._last_applied_profile = None
        self._fan_boost = hw.max_fan() is True
        self._fan_cool_since = None
        self._fan_hot_since = None
        self._fan_raw_since = None
        self._manual_auto_until = 0.0
        self._manual_emerg_since = None

    def on_manual_fan_mode(self, mode: str, now: float, hold_s: float = MANUAL_AUTO_HOLD_S) -> None:
        """Record an explicit user fan-mode choice from UI/tray.

        When the user turns Max Fan OFF ('auto'), pause autopilot's automatic fan-boost
        for `hold_s` seconds (default 10 min) so it does not immediately snap back to 100%,
        while keeping the RAPL power guard and >=97 C sustained emergency safety active.
        """
        if mode == "auto":
            self._fan_boost = False
            self._fan_cool_since = None
            self._fan_hot_since = None
            self._fan_raw_since = None
            self._manual_emerg_since = None
            self._manual_auto_until = now + max(0.0, float(hold_s))
        elif mode == "max":
            self._fan_boost = True
            self._fan_cool_since = None
            self._fan_hot_since = None
            self._fan_raw_since = None
            self._manual_emerg_since = None
            self._manual_auto_until = 0.0

    def sync_profile(self, mode: str | None) -> None:
        """Keep governor's tracked profile aligned with manual UI/tray picks."""
        if mode in self.LADDER:
            self.current = mode
            self._last_applied_profile = mode
            self._pending_downshift = None
            self._downshift_deadline = 0.0
            self._up_since = None

    def _detect_spike(self, temp: float, now: float) -> bool:
        """Detect if dT >= 7°C within a 3-second window using scalar variables.
        Safeguards:
        - Completely DISABLED when T_target < 75°C.
        - DISABLED during 20-second thermal rebound grace period following a downshift.
        """
        # Shift scalar window
        self._t0, self._temp0 = self._t1, self._temp1
        self._t1, self._temp1 = self._t2, self._temp2
        self._t2, self._temp2 = now, temp

        # Safeguard 1: Disabled if T_target < 75°C
        if temp < 75.0:
            return False

        # Safeguard 2: Disabled during 20-second thermal rebound grace period
        if now < self._rebound_until:
            return False

        # Check against oldest entry within 3.5s window
        if self._t0 > 0.0 and (now - self._t0) <= 3.5:
            if self._temp0 is not None and (temp - self._temp0) >= 7.0:
                return True
        if self._t1 > 0.0 and (now - self._t1) <= 3.5:
            if self._temp1 is not None and (temp - self._temp1) >= 7.0:
                return True
        return False

    def tick(self, cpu_temp: float | None, gpu_temp: float | None, on_ac: bool | None, now: float) -> str | None:
        """Periodic evaluation. Decides on a smoothed temperature, steps up one
        tier at a time only after the heat has been sustained, and steps down
        only after it has stayed low (asymmetric, with a gap between the
        up and down thresholds)."""
        if not self.enabled:
            return None

        raw = self.effective_temp(cpu_temp, gpu_temp)
        if raw is None:
            return None

        # Smoothed decision temperature (time-aware EWMA).
        if self._ema is None or now < self._ema_t:
            self._ema = raw
        else:
            alpha = 1.0 - math.exp(-(now - self._ema_t) / EMA_TAU_S)
            self._ema += alpha * (raw - self._ema)
        self._ema_t = now
        ema = self._ema

        # The fans may have been switched by hand (window, tray, command line, a saved profile). Adopt what the
        # hardware says, so a Max set by anyone is released after the cool-down and an Auto re-arms the safety net.
        maxed = hw.max_fan()
        if maxed is not None and maxed != self._fan_boost:
            self._fan_boost = maxed
            self._fan_cool_since = self._fan_hot_since = self._fan_raw_since = None

        guard_error = self._power_guard(raw, ema, now, on_ac)
        if guard_error:
            return guard_error

        fan_error = self._fan_safety(raw, ema, now)
        if fan_error:
            return fan_error

        # Kept for diagnostics / compatibility: consecutive ticks at >= 90 raw.
        self._sustained_90_ticks = self._sustained_90_ticks + 1 if raw >= 90.0 else 0

        spike = self._detect_spike(raw, now)

        perf_allowed = (on_ac is not False)
        curr = self.current or "balanced"
        if curr not in self.LADDER:
            curr = "balanced"
        # Detect external escalations (e.g. GNOME Power Mode or powerprofilesctl switching to
        # performance/max while governor thought it was balanced) so cool-down/battery guard act.
        actual_prof = hw.profile()
        if actual_prof in ("performance", "max") and curr == "balanced":
            curr = actual_prof
            self.current = actual_prof
            self._last_applied_profile = actual_prof
        curr_idx = self.LADDER.index(curr)

        # Battery guard: performance/max are AC-only; back off at once.
        if not perf_allowed and curr in ("performance", "max"):
            self._pending_downshift = None
            self._downshift_deadline = 0.0
            self._up_since = None
            return self._commit("balanced", now)

        # Heat never raises the power mode (2026-12-23): Performance also puts the CPU on full turbo, measured 80 C against
        # 62 C in Balanced with the same work, so "hot -> Performance" kept itself hot and the fans at 100 %.
        # Heat is answered by the fans (_fan_safety) and the watt limit (_power_guard); Performance is the user's own choice.
        # And it never steps below Balanced either: the only moves are down to Balanced (from Performance/Max after a
        # cool-down) or up from low-power to Balanced (pulling a manual Quiet pick back to the owner's floor).
        target_idx = 1

        if target_idx > curr_idx:
            # Step up exactly one tier, and only once the heat has been sustained.
            self._pending_downshift = None
            self._downshift_deadline = 0.0
            if self._up_since is None:
                self._up_since = now
            wait = UP_HOLD_S.get(curr, 0.0)
            emergency = ema >= EMERGENCY_TEMP
            if emergency:
                wait = min(wait, 3.0)
            elif spike and ema >= SPIKE_FASTPATH_MIN:
                wait = min(wait, 3.0)
            ready_at = self._up_since + wait
            if not emergency:
                ready_at = max(ready_at, self._last_change + MIN_DWELL_UP_S)
            if now >= ready_at:
                return self._commit(self.LADDER[curr_idx + 1], now)
            return None

        self._up_since = None

        if target_idx < curr_idx:
            # Step down: hold the lower reading before spinning down.
            target = self.LADDER[target_idx]
            if self._pending_downshift is None or target_idx < self.LADDER.index(self._pending_downshift):
                self._pending_downshift = target
                self._downshift_deadline = now + self._hold_time_s
            elif now >= self._downshift_deadline:
                downshift_target = self._pending_downshift
                self._pending_downshift = None
                self._rebound_until = now + 20.0
                return self._commit(downshift_target, now)
            return None

        self._pending_downshift = None
        return None

    @staticmethod
    def _is_docked() -> bool:
        """True when an external HDMI or DisplayPort monitor is connected."""
        import glob
        for st in glob.glob("/sys/class/drm/card*-HDMI-*/status") + glob.glob("/sys/class/drm/card*-DP-*/status"):
            try:
                if open(st).read().strip() == "connected":
                    return True
            except OSError:
                pass
        return False

    def _notify_thermal(self, title: str, body: str, now: float) -> None:
        """Silent thermal guard: desktop notifications disabled by owner preference."""
        self._last_alert_ts = now
        return

    def _base_pl_for_context(self, on_ac) -> tuple[int, int]:
        """Smart context ceiling: Docked (HDMI/DP+AC) = 45/65W, Undocked AC = 38/55W, Battery = 25/35W."""
        pl = (25, 35) if on_ac is False else (45, 65) if self._is_docked() else (38, 55)
        return (min(pl[0], self.ceiling[0]), min(pl[1], self.ceiling[1])) if self.ceiling else pl

    def _power_guard(self, raw: float, ema: float, now: float, on_ac=None) -> str | None:
        """Smart Predictive 4-Tier Stepped RAPL Controller (Autopilot v3.1).

        Eliminates the old 45W -> 25W cliff drop:
        - Normal (<86C raw, <83C ema): full context ceiling (45/65W docked, 38/55W laptop, 25/35W battery)
        - Warm   (>=86C raw or >=83C ema): smooth trim to 38/50W (keeps high clocks, cuts heat)
        - Hot    (>=91C raw or rapid rise >=4C/s above 84C): trim to 32/40W
        - Emergency (>=95C raw): hard 25/25W thermal safety floor + rate-limited desktop alert
        - Battery transition: immediately drops fan boost when unplugged (unless >=88C) to preserve battery.
        Recovers smoothly upward after 10s below 78C EMA instead of staying trapped at 25W.
        """
        prev_ac = getattr(self, "_prev_ac", None)
        if prev_ac is True and on_ac is False and self._fan_boost and raw < 88.0:
            self._fan_boost = False
            hw.set_max_fan(False)
        self._prev_ac = on_ac

        base_pl1, base_pl2 = self._base_pl_for_context(on_ac)
        # Predictive derivative (deg C / sec) from recent scalar history
        dt = (self._t2 - self._t1) if (self._temp1 is not None and self._temp2 is not None) else 0.0
        slope = ((self._temp2 - self._temp1) / dt) if dt > 0.2 else 0.0
        fast_spike = (raw >= 84.0 and slope >= 4.0)

        if raw >= 95.0:
            want = (25, 25)
            self._notify_thermal("MyOMEN Thermal Guard", f"Temp hit {raw:.0f}°C — capping CPU to 25W & Max Fan.", now)
        elif raw >= 91.0 or fast_spike:
            want = (min(base_pl1, 32), min(base_pl2, 40))
        elif raw >= 86.0 or ema >= 83.0:
            want = (min(base_pl1, 38), min(base_pl2, 50))
        else:
            want = (base_pl1, base_pl2)

        cur_pl = hw.power_limits_w() or (base_pl1, base_pl2)   # the real value: profiles, docking and the user change it too

        # Stepping DOWN (cooling): act immediately (0ms lag on thermal spike)
        if want[0] < cur_pl[0]:
            self._power_capped = want[0] < base_pl1
            self._guard_cool_since = None
            self._applied_pl = want
            return self._write_pl(*want)

        # Stepping UP (recovery): hold cool reading for 10s (ema < 78C and raw < 84C) before raising watts
        if want[0] > cur_pl[0]:
            if ema < 78.0 and raw < 84.0:
                if self._guard_cool_since is None:
                    self._guard_cool_since = now
                elif now - self._guard_cool_since >= 10.0:
                    # Step up smoothly one tier at a time
                    tiers = [25, 32, 38, 45]
                    next_pl1 = min(want[0], next((t for t in tiers if t > cur_pl[0]), want[0]))
                    next_pl2 = min(want[1], next_pl1 + 15 if next_pl1 < 45 else want[1])
                    self._applied_pl = (next_pl1, next_pl2)
                    self._power_capped = next_pl1 < base_pl1
                    self._guard_cool_since = now if next_pl1 < want[0] else None
                    return self._write_pl(next_pl1, next_pl2)
            else:
                self._guard_cool_since = None
        else:
            self._guard_cool_since = None
            self._power_capped = cur_pl[0] < base_pl1
        return None

    def _write_pl(self, pl1: int, pl2: int) -> str | None:
        self._pl_written = True
        return hw.set_power_limits_w(pl1, pl2)

    def _fan_safety(self, raw: float, ema: float, now: float) -> str | None:
        """Fans to 100% on heat (85 C held 8 s, or 93 C held 3 s), back to Auto after a sustained cool-down (smoothed, so blips do not restart it). Independent of the tier."""
        if self.auto_fan_locked:
            if self._fan_boost:
                self._fan_boost = False
            self._fan_cool_since = self._fan_hot_since = self._fan_raw_since = None
            return None
        if not self._fan_boost:
            if now < self._manual_auto_until:
                # Respect explicit user Auto Fan override; only intervene on sustained thermal emergency (>=97 C for 6 s).
                if raw >= MANUAL_AUTO_EMERGENCY_RAW:
                    if self._manual_emerg_since is None:
                        self._manual_emerg_since = now
                    elif now - self._manual_emerg_since >= MANUAL_AUTO_EMERGENCY_HOLD_S:
                        self._manual_auto_until = 0.0
                        self._manual_emerg_since = None
                        self._fan_boost = True
                        self._fan_cool_since = None
                        return hw.set_max_fan(True)
                else:
                    self._manual_emerg_since = None
                self._fan_hot_since = None
                self._fan_raw_since = None
                return None
            self._manual_emerg_since = None
            self._fan_raw_since = (self._fan_raw_since or now) if raw >= FAN_ON_RAW else None
            if raw < FAN_ON_TEMP:
                self._fan_hot_since = None
                return None
            if self._fan_hot_since is None:
                self._fan_hot_since = now
            if (self._fan_raw_since is not None and now - self._fan_raw_since >= FAN_ON_RAW_HOLD_S) or now - self._fan_hot_since >= FAN_ON_HOLD_S:
                self._fan_boost = True
                self._fan_cool_since = None
                self._fan_hot_since = None
                return hw.set_max_fan(True)
            return None
        if ema < FAN_OFF_EMA:
            if self._fan_cool_since is None:
                self._fan_cool_since = now
            elif now - self._fan_cool_since >= FAN_OFF_HOLD_S and self.current != "max":
                self._fan_boost = False
                self._fan_cool_since = None
                return hw.set_max_fan(False)
        else:
            self._fan_cool_since = None
        return None

    def _commit(self, target: str, now: float) -> str | None:
        self._last_change = now
        self._up_since = None
        return self._apply_profile(target)

    def _apply_profile(self, target: str) -> str | None:
        """Apply target profile to hardware with explicit fan restoration when leaving Max."""
        prev = self.current
        self.current = target
        errors = []

        # Explicit Fan Restoration: Whenever leaving Max mode, set Fan Mode back to Auto (pwm1_enable = 2)
        if prev == "max" and target != "max" and not self._fan_boost:   # the safety net releases the fans itself
            err_fan = hw.set_max_fan(False)
            if err_fan:
                errors.append(err_fan)

        if target != self._last_applied_profile:
            error = hw.set_profile(target)
            if error:
                errors.append(error)
            else:
                self._last_applied_profile = target
            if self._fan_boost and not hw.max_fan():   # set_profile() puts the fans on Auto; while it is hot they stay on
                error = hw.set_max_fan(True)
                if error:
                    errors.append(error)
            if self._power_capped:   # set_profile("max") raises PL1; preserve current stepped guard tier
                pl1, pl2 = getattr(self, "_applied_pl", (GUARD_CAP_W, GUARD_CAP_W))
                error = self._write_pl(pl1, pl2)
                if error:
                    errors.append(error)

        return "; ".join(errors) if errors else None
