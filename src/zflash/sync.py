# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Explicit local-source synchronization for remote application builds."""

import posixpath
import shlex
import subprocess
from pathlib import Path
from typing import Dict, List, Tuple

from zflash import session
from zflash.config import Config


def sync_settings(cfg: Config, name: str) -> Tuple[Dict, Path, str]:
    app = cfg.applications.get(name)
    if app is None:
        raise KeyError(f"unknown application '{name}'")
    for key in ("workspace", "source_dir", "local_source_dir"):
        if not app.get(key):
            raise ValueError(f"application '{name}' missing sync key: {key}")
    if Path(app["source_dir"]).is_absolute() or ".." in Path(app["source_dir"]).parts:
        raise ValueError("remote source_dir must be a safe workspace-relative path")

    local_root = Path(app.get("local_workspace", Path.cwd())).expanduser().resolve()
    local_source = Path(app["local_source_dir"]).expanduser()
    if not local_source.is_absolute():
        local_source = local_root / local_source
    local_source = local_source.resolve()
    if not local_source.is_dir():
        raise FileNotFoundError(f"local source directory not found: {local_source}")
    remote_source = posixpath.join(app["workspace"], app["source_dir"])
    return app, local_source, remote_source


def sync_argv(
    cfg: Config,
    app: Dict,
    local_source: Path,
    remote_source: str,
    dry_run: bool = False,
    delete: bool = False,
) -> List[str]:
    argv = ["rsync", "-az", "--itemize-changes"]
    if dry_run:
        argv.append("--dry-run")
    if delete:
        argv.append("--delete")
    excludes = [".git/", ".zflash/", "__pycache__/", "*.pyc"]
    build_dir = str(app.get("build_dir", "build")).rstrip("/")
    excludes.append(f"{build_dir}/")
    excludes += [str(item) for item in app.get("sync_exclude", [])]
    for exclude in dict.fromkeys(excludes):
        argv += ["--exclude", exclude]
    argv += [
        "-e",
        session.rsync_ssh_opts(cfg),
        f"{local_source}/",
        f"{cfg.server.host}:{shlex.quote(remote_source.rstrip('/') + '/')}",
    ]
    return argv


def sync_app(
    cfg: Config,
    name: str,
    dry_run: bool = False,
    delete: bool = False,
    yes: bool = False,
) -> int:
    if cfg.server.transport != "ssh":
        raise ValueError("source synchronization requires ssh transport")
    if delete and not dry_run and not yes:
        raise ValueError("remote deletion requires both --delete and --yes")
    session.require_session(cfg)
    app, local_source, remote_source = sync_settings(cfg, name)
    argv = sync_argv(cfg, app, local_source, remote_source, dry_run, delete)
    print(shlex.join(argv))
    return subprocess.call(argv)
