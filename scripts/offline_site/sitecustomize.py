"""Auto-loaded only when scripts/offline_site is prepended to PYTHONPATH."""

import os

if os.environ.get("AEGIS_OFFLINE_GUARD") == "1":
    from scripts.offline_guard import install_offline_guard

    install_offline_guard()
