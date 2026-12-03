# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Remote Twister execution with selective local report retrieval."""

import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from zflash import session
from zflash.config import Config


def twister_settings(cfg: Config, name: str) -> Tuple[Dict, Dict]:
    app = cfg.applications.get(name)
    if app is None:
        raise KeyError(f"unknown application '{name}'")
    for key in ("workspace", "source_dir", "board"):
        if not app.get(key):
            raise ValueError(f"application '{name}' missing test key: {key}")
    test = app.get("test", {})
    if not isinstance(test, dict):
        raise ValueError(f"application '{name}' test must be a mapping")
    return app, test


def twister_command(
    app: Dict,
    test: Dict,
    name: str,
    build_only: bool = False,
    scenario: Optional[str] = None,
    extra_args=None,
) -> Tuple[str, str]:
    workspace = app["workspace"]
    output = test.get("output_dir", f"twister-out/{name}")
    argv = [
        app.get("west", "west"),
        "twister",
        "-p",
        test.get("platform", app["board"]),
        "-T",
        test.get("test_dir", app["source_dir"]),
        "-O",
        output,
    ]
    if build_only:
        argv.append("--build-only")
    if scenario:
        argv += ["-s", scenario]
    argv += [str(arg) for arg in test.get("extra_args", [])]
    argv += [str(arg) for arg in extra_args or []]
    command = f"cd {shlex.quote(workspace)} && "
    if app.get("setup_command"):
        command += f"{app['setup_command']} && "
    command += shlex.join(argv)
    return command, output


def fetch_reports(cfg: Config, name: str, remote_output: str) -> Path:
    destination = cfg.storage_dir / "test-results" / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    destination.mkdir(parents=True, exist_ok=False)
    remote = remote_output.rstrip("/") + "/"
    argv = [
        "rsync",
        "-az",
        "--prune-empty-dirs",
        "--include",
        "*/",
        "--include",
        "twister.json",
        "--include",
        "*.xml",
        "--include",
        "*.log",
        "--exclude",
        "*",
        "-e",
        session.rsync_ssh_opts(cfg),
        f"{cfg.server.host}:{shlex.quote(remote)}",
        f"{destination}/",
    ]
    rc = subprocess.call(argv)
    if rc != 0:
        raise RuntimeError(f"failed to fetch Twister reports (rsync rc={rc})")
    print(f"test reports: {destination}")
    return destination


def test_app(cfg: Config, args) -> int:
    if cfg.server.transport != "ssh":
        raise ValueError("remote testing requires ssh transport")
    app, test = twister_settings(cfg, args.app)
    command, output = twister_command(
        app,
        test,
        args.app,
        args.build_only,
        args.scenario,
        args.extra_arg,
    )
    if args.dry_run:
        if args.sync:
            print(f"[dry-run] synchronize {args.app} source")
        print(f"[dry-run] {command}")
        if args.fetch_report:
            print(f"[dry-run] fetch JSON/XML/log reports from {output}")
        return 0

    session.require_session(cfg)
    if args.sync:
        from zflash.sync import sync_app

        rc = sync_app(cfg, args.app)
        if rc != 0:
            return rc
    rc = subprocess.call(session.ssh_argv(cfg, command))
    if args.fetch_report:
        try:
            fetch_reports(cfg, args.app, output)
        except RuntimeError as exc:
            if rc == 0:
                raise
            print(f"warning: {exc}; preserving Twister exit code {rc}", file=sys.stderr)
    return rc
