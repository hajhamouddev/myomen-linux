import os

import pytest

# test_logic.py is a standalone script (run: python3 tests/test_logic.py).
# It monkeypatches hw.* at import time and never restores it, so pytest must
# not import it alongside the unittest suites — the patches would leak into
# every other module collected in the same run.
collect_ignore = ["test_logic.py"]

# These read or set the real laptop. Anywhere else they are reported as skipped.
NEEDS_OMEN = {
    "test_lighting_and_audio",
    "test_01_hw_profile_api_and_normalization",
    "test_03_window_bidirectional_sync",
    "test_02_window_sleep_and_recovery",
    "test_typography_and_rapl",
}


def pytest_collection_modifyitems(items):
    if os.path.isdir("/sys/devices/platform/hp-wmi"):
        return
    for item in items:
        if item.name in NEEDS_OMEN:
            item.add_marker(pytest.mark.skip(reason="needs the OMEN hardware"))
