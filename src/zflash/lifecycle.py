# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Application inspection, bundle verification, and retention operations."""

import re
import shlex
import shutil
import subprocess
from pathlib import Path

from zflash import bundles, session
from zflash.config import Config
from zflash.manifest import MANIFEST_NAME, BundleManifest, verify_bundle

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def apps(cfg: Config) -> int:
    if not cfg.applications:
        print("No applications configured.")
        return 0
    status = 0
    for name, app in sorted(cfg.applications.items()):
        modes = []
        remote_keys = ("workspace", "source_dir", "build_dir", "board")
        remote_missing = [key for key in remote_keys if not app.get(key)]
        if not remote_missing:
            modes.append("remote-build")
        elif any(app.get(key) for key in remote_keys):
            modes.append(f"remote-build(missing: {','.join(remote_missing)})")
            status = 1

        local = app.get("local_build")
        server = app.get("server_flash")
        if local is not None or server is not None:
            missing = []
            if not isinstance(local, dict):
                missing.append("local_build")
            else:
                missing += [f"local_build.{key}" for key in remote_keys if not local.get(key)]
            if not isinstance(server, dict) or not server.get("board"):
                missing.append("server_flash.board")
            if missing:
                modes.append(f"server-deploy(missing: {','.join(missing)})")
                status = 1
            else:
                modes.append("server-deploy")
        board = app.get("board") or (local or {}).get("board", "?")
        if not modes:
            modes.append("invalid/incomplete")
            status = 1
        print(f"  {name:<24} {board:<32} {', '.join(modes)}")
    return status


def info(cfg: Config, selector: str, json_output: bool = False) -> int:
    manifest = bundles.find_bundle(cfg, selector)
    if json_output:
        print(manifest.to_json())
        return 0
    print(f"build       : {manifest.build_id}")
    print(f"name        : {manifest.name}")
    print(f"board       : {manifest.board or '?'}")
    print(f"flash board : {manifest.flash_board or '?'}")
    print(f"commit      : {manifest.commit or '?'}")
    print(f"dirty       : {manifest.dirty}")
    print(f"published   : {manifest.published_at}")
    print(f"success     : {manifest.success_known and manifest.success}")
    for image in manifest.images:
        print(
            f"  {image.id or image.file:<24} {image.file:<36} "
            f"{image.size:>10} bytes  {image.sha256}"
        )
    return 0


def verify(cfg: Config, selector: str, bundle_dir: str = "") -> int:
    if bundle_dir:
        path = Path(bundle_dir).expanduser().resolve()
        manifest = verify_bundle(path)
    else:
        manifest = bundles.find_bundle(cfg, selector)
        path = bundles.fetch_bundle(cfg, manifest.build_id)
        verify_bundle(path)
    print(f"verified {manifest.build_id}: {path}")
    return 0


def _local_bundles(cfg: Config):
    root = cfg.storage_dir / "bundles"
    entries = []
    if not root.is_dir():
        return entries
    for path in root.iterdir():
        if not path.is_dir() or not (path / MANIFEST_NAME).is_file():
            continue
        try:
            manifest = BundleManifest.from_json((path / MANIFEST_NAME).read_text())
        except (ValueError, OSError):
            continue
        entries.append((manifest, path))
    return sorted(entries, key=lambda entry: entry[0].published_at, reverse=True)


def prune(
    cfg: Config,
    keep: int = 10,
    remote: bool = False,
    apply: bool = False,
    yes: bool = False,
) -> int:
    if keep < 0:
        raise ValueError("--keep must be nonnegative")
    if remote:
        session.require_session(cfg)
        entries = [(manifest, None) for manifest in bundles.list_bundles(cfg)]
    else:
        entries = _local_bundles(cfg)
    candidates = entries[keep:]
    for manifest, path in candidates:
        location = cfg.server.host if remote else str(path)
        print(f"{'prune' if apply else 'would prune'} {manifest.build_id}  {location}")
    print(f"{len(candidates)} bundle(s) selected; keeping {min(keep, len(entries))}")
    if not apply or not candidates:
        if not apply:
            print("dry run only; use --apply to delete selected bundles")
        return 0
    if remote and not yes:
        raise ValueError("remote pruning requires --apply --yes")

    for manifest, path in candidates:
        if not _SAFE_ID.fullmatch(manifest.build_id):
            raise ValueError(f"unsafe build ID '{manifest.build_id}'")
        if remote:
            root = cfg.server.publish_root.strip("/") or "."
            target = f"{root}/{manifest.build_id}"
            rc = subprocess.call(session.ssh_argv(cfg, f"rm -rf -- {shlex.quote(target)}"))
            if rc != 0:
                return rc
        else:
            shutil.rmtree(path)
    return 0
