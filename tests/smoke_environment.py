"""Isolated local application paths for tests and smoke servers."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from lumavest import config, paths


@contextmanager
def isolated_lumavest(root: Path) -> Iterator[None]:
    """Give a test process a fresh database, configuration and log directory."""
    no_proxy = os.environ.get("no_proxy") or os.environ.get("NO_PROXY")
    loopback_bypass = ",".join(filter(None, (no_proxy, "127.0.0.1", "localhost", "::1")))
    with (
        patch.object(paths, "user_data_dir", return_value=str(root / "data")),
        patch.object(paths, "user_config_dir", return_value=str(root / "config")),
        patch.object(paths, "user_cache_dir", return_value=str(root / "cache")),
        patch.dict(os.environ, {
            "LUMAVEST_DB_PATH": str(root / "data" / "lumavest.db"),
            "NO_PROXY": loopback_bypass,
            "no_proxy": loopback_bypass,
        }),
    ):
        # Keep explicit acceptance test variables while discarding app overrides.
        for name in list(os.environ):
            if name.startswith("LUMAVEST_") and "__" in name:
                del os.environ[name]
        config.load(reload=True)
        try:
            yield
        finally:
            config._load_cached.cache_clear()
