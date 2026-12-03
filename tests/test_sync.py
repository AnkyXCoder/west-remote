# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import pytest

from zflash import sync
from zflash.config import Config, ServerConfig


def _cfg(tmp_path):
    source = tmp_path / "app"
    source.mkdir()
    return Config(
        server=ServerConfig(host="build@server"),
        applications={
            "gpio": {
                "workspace": "zephyrproject",
                "source_dir": "apps/gpio",
                "local_source_dir": str(source),
                "build_dir": "build",
            }
        },
    )


def test_sync_dry_run_uses_structured_rsync(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    calls = []
    monkeypatch.setattr(sync.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(sync.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert sync.sync_app(cfg, "gpio", dry_run=True) == 0
    argv = calls[0]
    assert isinstance(argv, list)
    assert "--dry-run" in argv
    assert "--delete" not in argv
    assert ["--exclude", ".git/"] == argv[argv.index(".git/") - 1 : argv.index(".git/") + 1]


def test_sync_delete_requires_confirmation(tmp_path):
    cfg = _cfg(tmp_path)
    with pytest.raises(ValueError, match="--delete.*--yes"):
        sync.sync_app(cfg, "gpio", delete=True)
