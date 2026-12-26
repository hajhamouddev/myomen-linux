#!/usr/bin/env python3
"""Regression tests for the Autopilot safety bugs found in review (2026-12-24):
- it must never step below Balanced (by design);
- it must restore the power limits that were there before it capped/trimmed them;
- a low-power profile gets pulled back up to Balanced, never left below it."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gui"))
from omensense import hw, smart


def mock_hw(profile="balanced", maxed=False, pl=(45, 107)):
    state = {"profile": profile, "max": maxed, "pl": tuple(pl), "profile_writes": [], "pl_writes": []}

    def get_profile():
        if state["profile"] == "performance" and state["max"]:
            return "max"
        return state["profile"]

    def set_profile(p):
        state["profile_writes"].append(p)
        if p == "max":
            state["profile"] = "performance"
            state["max"] = True
        else:
            state["profile"] = p
            state["max"] = False

    def get_max():
        return state["max"]

    def set_max(on):
        state["max"] = bool(on)

    def get_pl():
        return state["pl"]

    def set_pl(a, b):
        state["pl_writes"].append((a, b))
        state["pl"] = (a, b)

    patches = mock.patch.multiple(
        hw,
        profile=lambda: get_profile(),
        profile_choices=lambda: ["low-power", "balanced", "performance", "max"],
        set_profile=set_profile,
        profile_path=lambda: "/mock",
        max_fan=get_max,
        set_max_fan=set_max,
        power_limits_w=get_pl,
        set_power_limits_w=set_pl,
    )
    return state, patches


def run(gov, temps, on_ac=True, maxed_update=None):
    for i, t in enumerate(temps, 1):
        gov.tick(t, 45, on_ac, float(i))


def test_never_steps_below_balanced_from_balanced():
    state, patches = mock_hw(profile="balanced")
    with patches, mock.patch.object(smart.BabySmartGovernor, "_is_docked", staticmethod(lambda: False)):
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        run(gov, [50] * 130)
    assert "low-power" not in state["profile_writes"], state["profile_writes"]
    assert state["profile"] == "balanced"


def test_never_steps_below_balanced_from_performance():
    state, patches = mock_hw(profile="performance")
    with patches, mock.patch.object(smart.BabySmartGovernor, "_is_docked", staticmethod(lambda: False)):
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        run(gov, [50] * 130)
    assert "low-power" not in state["profile_writes"], state["profile_writes"]
    assert state["profile"] == "balanced"


def test_low_power_is_pulled_up_to_balanced():
    state, patches = mock_hw(profile="low-power")
    with patches, mock.patch.object(smart.BabySmartGovernor, "_is_docked", staticmethod(lambda: False)):
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        run(gov, [55] * 20)
    assert state["profile"] == "balanced", state["profile_writes"]


def test_stop_restores_power_limits_after_thermal_cap():
    state, patches = mock_hw(profile="balanced", pl=(40, 60))
    with patches, mock.patch.object(smart.BabySmartGovernor, "_is_docked", staticmethod(lambda: False)):
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        run(gov, [96] * 3)                      # >=95 C: caps to 25/25
        assert state["pl"] == (25, 25), state["pl_writes"]
        gov.stop()
    assert state["pl"] == (40, 60), f"expected the pre-autopilot limits back, got {state['pl']}"


def test_stop_restores_power_limits_after_context_trim():
    state, patches = mock_hw(profile="balanced", pl=(45, 107))
    with patches, mock.patch.object(smart.BabySmartGovernor, "_is_docked", staticmethod(lambda: False)):
        gov = smart.BabySmartGovernor()
        gov.start(0.0)
        run(gov, [55] * 3)                      # undocked AC context trims to 38/55
        assert state["pl"] == (38, 55), state["pl_writes"]
        gov.stop()
    assert state["pl"] == (45, 107), f"expected the pre-autopilot limits back, got {state['pl']}"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except AssertionError as err:
            failed += 1
            print(f"FAIL {t.__name__}: {err}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
