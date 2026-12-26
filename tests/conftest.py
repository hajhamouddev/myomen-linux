# test_logic.py is a standalone script (run: python3 tests/test_logic.py).
# It monkeypatches hw.* at import time and never restores it, so pytest must
# not import it alongside the unittest suites — the patches would leak into
# every other module collected in the same run.
collect_ignore = ["test_logic.py"]
