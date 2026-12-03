# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Build locally, install a verified bundle on the server, and flash there."""

import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from zflash import session
from zflash.config import Config
from zflash.monitor import monitor_for_app
from zflash.publish import publish_local

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def _path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def deployment_settings(cfg: Config, name: str) -> Tuple[Dict, Dict, Path, Path, Path]:
    app = cfg.applications.get(name)
    if app is None:
        known = ", ".join(sorted(cfg.applications)) or "(none configured)"
        raise KeyError(f"unknown application '{name}'. Configured: {known}")
    local = app.get("local_build")
    server = app.get("server_flash")
    if not isinstance(local, dict) or not isinstance(server, dict):
        raise ValueError(f"application '{name}' needs local_build and server_flash mappings")
    missing = [k for k in ("workspace", "source_dir", "build_dir", "board") if not local.get(k)]
    if not server.get("board"):
        missing.append("server_flash.board")
    if missing:
        raise ValueError(f"application '{name}' missing keys: {', '.join(missing)}")

    workspace = Path(local["workspace"]).expanduser()
    if not workspace.is_absolute():
        workspace = Path.cwd() / workspace
    workspace = workspace.resolve()
    source = _path(workspace, local["source_dir"])
    build = _path(workspace, local["build_dir"])
    if not workspace.is_dir() or not source.is_dir():
        raise FileNotFoundError(f"local workspace/source does not exist: {workspace}, {source}")
    return local, server, workspace, source, build


def local_build_argv(
    local: Dict, workspace: Path, source: Path, build: Path, pristine: Optional[str] = None
) -> List[str]:
    argv = [
        str(local.get("west", "west")),
        "build",
        "-b",
        str(local["board"]),
        "-d",
        str(build),
    ]
    pristine = pristine or local.get("pristine")
    if pristine:
        if pristine not in ("auto", "always", "never"):
            raise ValueError("pristine must be auto, always, or never")
        argv += ["-p", pristine]
    if local.get("sysbuild"):
        argv.append("--sysbuild")
    if local.get("cmake_only"):
        argv.append("--cmake-only")
    argv.append(str(source))
    argv += [str(arg) for arg in local.get("extra_args", [])]
    return argv


def preflight_server(cfg: Config) -> None:
    if cfg.server.transport != "ssh":
        raise ValueError("server deployment requires ssh transport")
    session.require_session(cfg)
    proc = subprocess.run(
        session.ssh_argv(cfg, "command -v zflash"), capture_output=True, text=True
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError("zflash not found on server; install zephyr-remote-flash there first")


def _cleanup_upload(cfg: Config, staging: str) -> None:
    subprocess.run(
        session.ssh_argv(cfg, f"rm -rf -- {shlex.quote(staging)}"),
        capture_output=True,
    )


def upload_bundle(cfg: Config, bundle_dir: Path) -> str:
    bundle_dir = Path(bundle_dir).resolve()
    build_id = bundle_dir.name
    if not _SAFE_ID.fullmatch(build_id):
        raise ValueError(f"unsafe build ID '{build_id}'")
    root = cfg.server.publish_root.strip("/") or "."
    staging = f"{root}/.{build_id}.upload"
    final = f"{root}/{build_id}"

    proc = subprocess.run(
        session.ssh_argv(cfg, f"mkdir -p -- {shlex.quote(root)}"),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"cannot create server publish root: {proc.stderr.strip()}")

    argv = [
        "rsync",
        "-az",
        "-e",
        session.rsync_ssh_opts(cfg),
        f"{bundle_dir}/",
        f"{cfg.server.host}:{shlex.quote(staging)}",
    ]
    print(f"uploading {build_id} to {cfg.server.host}:{staging}")
    if subprocess.call(argv) != 0:
        _cleanup_upload(cfg, staging)
        raise RuntimeError("bundle upload failed; nothing was flashed")

    command = (
        f"zflash install --bundle-dir {shlex.quote(staging)} "
        f"--publish-root {shlex.quote(root)} --print-build-id"
    )
    proc = subprocess.run(session.ssh_argv(cfg, command), capture_output=True, text=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    if proc.returncode != 0 or proc.stdout.strip().splitlines()[-1:] != [build_id]:
        _cleanup_upload(cfg, staging)
        raise RuntimeError("server bundle verification/install failed; nothing was flashed")
    return final


def remote_flash_argv(
    server: Dict,
    bundle: str,
    images: Optional[List[str]] = None,
    all_images: bool = False,
) -> str:
    argv = [
        "zflash",
        "flash",
        "--bundle",
        bundle,
        "--board",
        str(server["board"]),
    ]
    if server.get("runner"):
        argv += ["--runner", str(server["runner"])]
    if server.get("probe"):
        argv += ["--probe", str(server["probe"])]
    for image in images or []:
        argv += ["--image", image]
    if all_images:
        argv.append("--all-images")
    return shlex.join(argv)


def _record(
    cfg: Config,
    app: str,
    build_id: str,
    bundle: str,
    server: Dict,
    images,
    location,
    all_images: bool = False,
):
    state = cfg.storage_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    data = {
        "direction": "server",
        "app": app,
        "server": cfg.server.host,
        "build_id": build_id,
        "bundle": bundle,
        "flash_board": server["board"],
        "runner": server.get("runner"),
        "probe": server.get("probe"),
        "images": images or [],
        "all_images": all_images,
        "monitor_location": location,
        "flashed_at": time.time(),
    }
    (state / "last_deploy.json").write_text(json.dumps(data, indent=2))


def deploy(cfg: Config, args) -> int:
    local, server, workspace, source, build = deployment_settings(cfg, args.app)
    server = dict(server)
    for key in ("board", "runner", "probe"):
        value = getattr(args, key, None)
        if value:
            server[key] = value
    images = list(getattr(args, "image", []) or [])
    all_images = getattr(args, "all_images", False)
    if images and all_images:
        raise ValueError("--image and --all-images are mutually exclusive")
    raw_image_map = local.get("image_map")
    if raw_image_map is not None and not isinstance(raw_image_map, dict):
        raise ValueError("local_build.image_map must be a mapping of ID to artifact path")
    image_map = (
        {image_id: _path(workspace, filename) for image_id, filename in raw_image_map.items()}
        if raw_image_map is not None
        else None
    )
    if (all_images or len(images) > 1) and image_map is None:
        raise ValueError("multi-image deployment requires local_build.image_map")
    location = args.monitor_location or server.get("monitor_location", "server")
    if location not in ("server", "local"):
        raise ValueError("monitor location must be server or local")
    build_argv = local_build_argv(local, workspace, source, build, args.pristine)

    if args.dry_run:
        if not args.skip_build:
            print(f"[dry-run] cd {shlex.quote(str(workspace))} && {shlex.join(build_argv)}")
        print("[dry-run] create a verified local bundle from", build)
        print(f"[dry-run] upload to {cfg.server.host}:{cfg.server.publish_root}/.<build-id>.upload")
        print("[dry-run] verify and atomically install the exact server bundle")
        print(f"[dry-run] {remote_flash_argv(server, '<server-bundle>', images, all_images)}")
        if args.monitor:
            print(f"[dry-run] monitor {location} UART after successful flashing")
        return 0

    preflight_server(cfg)
    if not args.skip_build:
        print(f"building {args.app} locally in {workspace}")
        rc = subprocess.call(build_argv, cwd=workspace)
        if rc != 0:
            print(f"local build failed (rc={rc}); nothing was uploaded or flashed", file=sys.stderr)
            return rc

    bundle_dir = publish_local(
        build,
        cfg.storage_dir / "uploads",
        name=args.app,
        board=str(local["board"]),
        flash_board=str(server["board"]),
        runner=str(server.get("runner", "")),
        source_dir=source,
        image_map=image_map,
    )
    print(f"created local bundle: {bundle_dir.name}")
    remote_bundle = upload_bundle(cfg, bundle_dir)
    command = remote_flash_argv(server, remote_bundle, images, all_images)
    print(f"flashing on {cfg.server.host}: {command}")
    rc = subprocess.call(session.ssh_argv(cfg, command))
    if rc != 0:
        print(f"server flash failed (rc={rc}); monitor was not started", file=sys.stderr)
        return rc

    _record(cfg, args.app, bundle_dir.name, remote_bundle, server, images, location, all_images)
    print("server flash complete.")
    if args.monitor:
        return monitor_for_app(cfg, args.app, location)
    return 0
