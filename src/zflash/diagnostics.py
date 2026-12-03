# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Local and server preflight diagnostics for configured deployment topologies."""

import importlib.util
import os
import shlex
import shutil
import subprocess
from pathlib import Path

from zflash import session
from zflash.boards import get_board
from zflash.config import Config

_RUNNER_TOOLS = {
    "jlink": "JLinkExe",
    "pyocd": "pyocd",
    "blhost": "blhost",
}


def _which(tool: str):
    if tool == "JLinkExe":
        return shutil.which("JLinkExe") or shutil.which("JLinkExeCommander")
    return shutil.which(tool)


def _remote(cfg: Config, command: str):
    return subprocess.run(session.ssh_argv(cfg, command), capture_output=True, text=True)


def _check(failures, label: str, ok: bool, detail: str = "") -> None:
    print(f"  {label:<30} {'ok' if ok else 'FAIL'}{': ' + detail if detail else ''}")
    if not ok:
        failures.append(label)


def doctor(cfg: Config, deep: bool = False, app_name: str = None) -> int:
    checks = {
        "ssh": shutil.which("ssh"),
        "rsync": shutil.which("rsync"),
        "JLinkExe": _which("JLinkExe"),
        "JLinkRemoteServer": shutil.which("JLinkRemoteServer"),
        "pyocd": shutil.which("pyocd"),
        "blhost": shutil.which("blhost"),
    }
    for tool, path in checks.items():
        print(f"  {tool:<18} {'ok: ' + path if path else 'MISSING'}")

    print(f"\n  transport : {cfg.server.transport}")
    print(f"  server    : {cfg.server.host or cfg.server.http_url}")
    if cfg.server.transport == "ssh":
        print(f"  session   : {session.status(cfg)}")
    print(f"  board     : {cfg.flash.board}")
    print(f"  publish   : {cfg.server.publish_root}")
    print(f"  apps      : {', '.join(sorted(cfg.applications)) or '(none)'}")
    if not deep:
        return 0

    failures = []
    print("\ndeep checks:")
    _check(failures, "local ssh", bool(shutil.which("ssh")))
    _check(failures, "local rsync", bool(shutil.which("rsync")))
    if cfg.server.transport == "ssh":
        connected = session.is_connected(cfg)
        _check(failures, "SSH session", connected)
        if connected:
            for tool in ("zflash", "rsync"):
                proc = _remote(cfg, f"command -v {tool}")
                _check(failures, f"server {tool}", proc.returncode == 0, proc.stdout.strip())
            root = cfg.server.publish_root.strip("/") or "."
            command = (
                f"(test -d {shlex.quote(root)} && test -w {shlex.quote(root)}) "
                '|| test -w "$HOME"'
            )
            _check(failures, "server publish access", _remote(cfg, command).returncode == 0)
    else:
        for app in cfg.applications.values():
            if "local_build" in app or "workspace" in app:
                failures.append("SSH transport")

    apps = cfg.applications
    if app_name:
        if app_name not in apps:
            raise KeyError(f"unknown application '{app_name}'")
        apps = {app_name: apps[app_name]}
    if any(
        all(app.get(key) for key in ("workspace", "source_dir", "build_dir", "board"))
        for app in apps.values()
    ):
        profile = get_board(cfg.flash.board)
        runner = cfg.flash.runner or profile.runner
        tool = _RUNNER_TOOLS[runner]
        _check(failures, f"local flasher {tool}", _which(tool) is not None)
        if cfg.console.port:
            port = cfg.console.port
            _check(
                failures,
                "local UART",
                Path(port).exists() and os.access(port, os.R_OK | os.W_OK),
                port,
            )
    for name, app in sorted(apps.items()):
        local = app.get("local_build")
        server = app.get("server_flash")
        if app.get("workspace") and cfg.server.transport == "ssh" and session.is_connected(cfg):
            workspace = app["workspace"]
            source = f"{workspace}/{app.get('source_dir', '')}"
            remote_ok = (
                _remote(
                    cfg,
                    f"command -v {shlex.quote(app.get('west', 'west'))} && "
                    f"test -d {shlex.quote(workspace)} && test -d {shlex.quote(source)}",
                ).returncode
                == 0
            )
            _check(failures, f"{name} remote build", remote_ok)
        if local:
            workspace = Path(local.get("workspace", ".")).expanduser()
            if not workspace.is_absolute():
                workspace = Path.cwd() / workspace
            source = Path(local.get("source_dir", ""))
            if not source.is_absolute():
                source = workspace / source
            _check(
                failures,
                f"{name} local paths",
                workspace.is_dir() and source.is_dir(),
            )
            west = str(local.get("west", "west"))
            west_path = Path(west).expanduser()
            if os.sep in west:
                if not west_path.is_absolute():
                    west_path = workspace / west_path
                west_ok = west_path.is_file() and os.access(west_path, os.X_OK)
            else:
                west_ok = shutil.which(west) is not None
            _check(failures, f"{name} local west", west_ok, west)
        if server:
            runner = server.get("runner") or get_board(server["board"]).runner
            tool = _RUNNER_TOOLS[runner]
            if cfg.server.transport == "ssh" and session.is_connected(cfg):
                proc = _remote(cfg, f"command -v {tool}")
                _check(failures, f"{name} server {tool}", proc.returncode == 0)
            location = server.get("monitor_location", "server")
            console = server.get("console", {})
            if location == "server" and cfg.server.transport == "ssh" and session.is_connected(cfg):
                port = console.get("port") or cfg.remote_console.port
                ok = (
                    bool(port)
                    and _remote(
                        cfg, f"test -r {shlex.quote(str(port))} && test -w {shlex.quote(str(port))}"
                    ).returncode
                    == 0
                )
                _check(failures, f"{name} server UART", ok, str(port or "unset"))
            if location == "local":
                port = cfg.console.port
                ok = bool(port) and Path(port).exists() and os.access(port, os.R_OK | os.W_OK)
                _check(failures, f"{name} local UART", ok, str(port or "unset"))
                _check(
                    failures,
                    f"{name} local pyserial",
                    importlib.util.find_spec("serial") is not None,
                )
    if failures:
        print(f"\nfailed: {', '.join(failures)}")
        return 1
    print("\nall required deep checks passed")
    return 0
