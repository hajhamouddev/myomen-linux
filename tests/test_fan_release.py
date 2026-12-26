#!/usr/bin/env python3
"""2026-12-23: the fans stayed locked at 100 %. A one-second blip must not start them, blips must not keep them on, and a max fan left by a restart is released."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gui"))
from omensense import hw, smart


def governor(maxed):
    state = {"max": maxed, "profile": "performance"}
    def set_max(on): state["max"] = on
    def set_profile(p): state["profile"] = p
    patches = mock.patch.multiple(hw, max_fan=lambda: state["max"], set_max_fan=set_max, profile=lambda: state["profile"],
                                  set_profile=set_profile, profile_path=lambda: "/mock", power_limits_w=lambda: (45, 65),
                                  set_power_limits_w=lambda *_: None)
    return state, patches


def run(maxed, temps):
    state, patches = governor(maxed)
    with patches:
        gov = smart.BabySmartGovernor()
        assert gov.start(0.0) is None
        seen = []
        for i, t in enumerate(temps, 1):
            gov.tick(t, 45, True, float(i))
            seen.append(state["max"])
    return seen


def test_blip_does_not_start_fans():
    assert not any(run(False, [72] * 30 + [98] + [72] * 30 + [97] + [72] * 30))


def test_real_heat_starts_fans_fast():
    assert run(False, [72] * 10 + [95] * 5)[-1] is True


def test_fans_release_despite_blips():
    assert run(False, [95] * 10 + ([72] * 19 + [96]) * 12)[-1] is False


def test_max_left_by_restart_is_released():
    assert run(True, [72] * 90)[-1] is False


def test_fans_stay_while_hot():
    assert run(False, [95] * 10 + [88] * 120)[-1] is True


def manual(sequence, boost_profile="performance"):
    """Run temps while someone switches the fans by hand at given seconds: {second: on}."""
    temps, switches = sequence
    state, patches = governor(False)
    with patches:
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        for i, t in enumerate(temps, 1):
            if i in switches:
                state["max"] = switches[i]
            gov.tick(t, 45, True, float(i))
    return state, gov


def test_max_picked_by_hand_is_released_after_cooling():
    assert manual(([60] * 90, {5: True}))[0]["max"] is False


def test_auto_picked_by_hand_rearms_the_safety_net():
    assert manual(([95] * 30, {10: False}))[0]["max"] is True


def test_heat_lowers_the_mode_and_keeps_the_fans():
    state, patches = governor(False)
    with patches:
        def set_profile(p): state["profile"], state["max"] = p, False   # like hw.set_profile
        with mock.patch.object(hw, "set_profile", set_profile):
            gov = smart.BabySmartGovernor()
            gov.start(0.0)                      # starts in Performance
            for i in range(1, 100):
                gov.tick(89, 45, True, float(i))
    assert state["profile"] == "balanced" and state["max"] is True


def test_heat_never_raises_the_mode():
    state, patches = governor(False)
    state["profile"] = "balanced"
    with patches:
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        for i in range(1, 200):
            gov.tick(96, 45, True, float(i))
    assert state["profile"] == "balanced" and state["max"] is True


def test_cpu_limit_picked_by_hand_is_kept():
    pl = {"v": (25, 35)}
    state, patches = governor(False)
    with patches, mock.patch.multiple(hw, power_limits_w=lambda: pl["v"], set_power_limits_w=lambda a, b: pl.update(v=(a, b))):
        gov = smart.BabySmartGovernor()
        gov.ceiling = (25, 35)
        gov.start(0.0)
        for i in range(1, 120):
            gov.tick(55, 45, True, float(i))
    assert pl["v"] == (25, 35)


def test_manual_auto_override_prevents_immediate_fan_snapback():
    """Explicit UI/tray Auto Fan pauses autopilot fan-boost at 89 C; >=97 C sustained 6s still protects hardware."""
    state, patches = governor(True)
    with patches:
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        # User clicks Auto Fan at t=10 while CPU is 89 C
        gov.on_manual_fan_mode("auto", 10.0)
        state["max"] = False
        for t in range(11, 120):
            gov.tick(89, 45, True, float(t))
        assert state["max"] is False, "Manual Auto Fan snapped back to Max at 89 C"
        # Sustained 97 C emergency for 6+ seconds must still engage fans
        for t in range(120, 128):
            gov.tick(97, 45, True, float(t))
        assert state["max"] is True, "Sustained 97 C emergency did not override manual Auto"


def test_external_performance_profile_is_detected_and_stepped_down():
    """If an external tool switches platform_profile to performance, governor detects it and steps down to balanced."""
    state, patches = governor(False)
    state["profile"] = "balanced"
    with patches:
        gov = smart.BabySmartGovernor(hold_time_s=60.0)
        gov.start(0.0)
        gov.tick(65, 45, True, 1.0)
        # External tool escalates profile to performance
        state["profile"] = "performance"
        gov.tick(65, 45, True, 2.0)
        assert gov.current == "performance"
        gov.tick(65, 45, True, 63.0)
        assert state["profile"] == "balanced" and gov.current == "balanced"
