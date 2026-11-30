from __future__ import annotations

import os


# The web workbench tests exercise the historical multi-account isolation paths
# (user 002 and friends). Production first-run creates only the single local
# primary account unless this explicit test switch is enabled.
os.environ.setdefault("WILLFATE_TEST_MULTI_USER", "1")
