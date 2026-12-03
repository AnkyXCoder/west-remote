# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Local serial monitoring and server serial streaming over SSH."""

import shlex
import subprocess
import sys
from typing import Optional

from zflash import session
from zflash.config import Config


def local_monitor(port: str, baud: int) -> int:
    if not port:
        print("no serial port. Use --port or set console.port in config.", file=sys.stderr)
        return 1
    try:
        import serial
    except ImportError:
        print("pyserial not installed: pip install zephyr-remote-flash[uart]", file=sys.stderr)
        return 1

    print(f"{port} @ {baud} (Ctrl-C to exit)")
    try:
        with serial.Serial(port, baud, timeout=0.5) as ser:
            while True:
                data = ser.read(4096)
                if data:
                    sys.stdout.write(data.decode("utf-8", "replace"))
                    sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    except serial.SerialException as exc:
        print(f"serial monitor failed: {exc}", file=sys.stderr)
        return 1
    return 0


def remote_monitor(
    cfg: Config,
    app_name: Optional[str] = None,
    port: Optional[str] = None,
    baud: Optional[int] = None,
) -> int:
    if cfg.server.transport != "ssh":
        print("remote monitoring requires ssh transport", file=sys.stderr)
        return 1
    session.require_session(cfg)

    console = {
        "port": cfg.remote_console.port,
        "baud": cfg.remote_console.baud,
    }
    if app_name:
        app = cfg.applications.get(app_name)
        if app is None:
            raise KeyError(f"unknown application '{app_name}'")
        console.update(app.get("server_flash", {}).get("console", {}))
    port = port or console.get("port")
    baud = baud or int(console.get("baud", 115200))
    if not port:
        print(
            "no server serial port. Use --port, remote_console.port, or "
            "applications.APP.server_flash.console.port.",
            file=sys.stderr,
        )
        return 1

    command = f"zflash monitor --port {shlex.quote(str(port))} " f"--baud {int(baud)}"
    print(f"monitoring server UART {port} @ {baud} over SSH (Ctrl-C to exit)")
    return subprocess.call(session.ssh_argv(cfg, command))


def monitor_for_app(
    cfg: Config,
    app_name: str,
    location: str,
    port: Optional[str] = None,
    baud: Optional[int] = None,
) -> int:
    if location == "server":
        return remote_monitor(cfg, app_name, port, baud)
    if location == "local":
        return local_monitor(port or cfg.console.port, baud or cfg.console.baud)
    raise ValueError(f"unknown monitor location '{location}' (server|local)")
