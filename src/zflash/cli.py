# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""zflash / west remote CLI.

Primary commands:
    setup connect disconnect status apps builds info verify fetch flash reflash
    monitor doctor build sync deploy test prepare-debug prune publish install serve

Compatibility aliases kept for existing scripts: init, list, pull, console.
"""

import argparse
import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import List, Optional

from zflash import __version__
from zflash.artifact import Artifact
from zflash.boards import BoardProfile, get_board, load_boards
from zflash.config import EXAMPLE_CONFIG, USER_CONFIG, load_config
from zflash.manifest import bundle_image_path, verify_bundle
from zflash import session


def _size_str(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB"):
        if value < 1024 or unit == "MiB":
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.0f} MiB"


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise SystemExit(130)
    return answer or default


def _pick(items: List, prompt: str = "Select") -> Optional[object]:
    if not items:
        print("nothing to select from", file=sys.stderr)
        return None
    if len(items) == 1:
        return items[0]
    for i, item in enumerate(items):
        print(f"  [{i + 1:2d}] {item}")
    try:
        choice = input(f"{prompt} [1-{len(items)}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    try:
        idx = int(choice) - 1
    except ValueError:
        print("invalid selection", file=sys.stderr)
        return None
    if not 0 <= idx < len(items):
        print("invalid selection", file=sys.stderr)
        return None
    return items[idx]


def _pick_artifact(artifacts: List[Artifact], prompt: str = "Select artifact"):
    if not artifacts:
        print("No artifacts found on the server.", file=sys.stderr)
        return None
    labels = [f"{a.display_name}  ({_size_str(a.size)}, {a.age()})" for a in artifacts]
    chosen = _pick(labels, prompt)
    if chosen is None:
        return None
    return artifacts[labels.index(chosen)]


def _filter(artifacts: List[Artifact], name: Optional[str]) -> List[Artifact]:
    if not name:
        return artifacts
    needle = name.lower()
    return [a for a in artifacts if needle in a.name.lower()]


def _load(args):
    cfg = load_config(getattr(args, "project_dir", None))
    if getattr(args, "host", None):
        cfg.server.host = args.host
    if getattr(args, "url", None):
        cfg.server.transport = "http"
        cfg.server.http_url = args.url
    if getattr(args, "board", None):
        cfg.flash.board = args.board
    if getattr(args, "runner", None):
        cfg.flash.runner = args.runner
    if getattr(args, "probe", None):
        cfg.flash.probe = args.probe
    return cfg


def _need_host(cfg) -> None:
    if cfg.server.transport == "http":
        if not cfg.server.http_url:
            raise ValueError("no server URL. Set server.http_url or use --url")
    elif not cfg.server.host:
        raise ValueError("no server host configured. Run 'west remote setup' or set server.host")


# ---------------------------------------------------------------- session


def cmd_connect(args):
    cfg = _load(args)
    _need_host(cfg)
    if cfg.server.transport != "ssh":
        print("connect is only meaningful for ssh transport")
        return 1
    ok, msg = session.connect(cfg)
    print(("connected: " if ok else "failed: ") + msg)
    return 0 if ok else 1


def cmd_disconnect(args):
    cfg = _load(args)
    ok, msg = session.disconnect(cfg)
    print(msg if ok else f"disconnect failed: {msg}")
    return 0 if ok else 1


def cmd_status(args):
    cfg = _load(args)
    _need_host(cfg)
    if cfg.server.transport == "ssh":
        print(f"server : {cfg.server.host}")
        print(f"session: {session.status(cfg)}")
    else:
        print(f"server : {cfg.server.http_url} (http, no session)")
    print(f"board  : {cfg.flash.board}")
    return 0


# ------------------------------------------------------------------ setup


def cmd_setup(args):
    cfg_path = USER_CONFIG
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    print("west remote setup — configuring your server machine\n")

    host = _ask("SSH host or alias (e.g. build@server or ~/.ssh/config alias)")
    if not host:
        print("host is required")
        return 1

    print("\ntesting ssh connection (you may be prompted once)...")
    probe = subprocess.run(["ssh", host, "true"], capture_output=False)
    if probe.returncode != 0:
        print("ssh test failed; check VPN/credentials and re-run setup")
        return 1

    boards = sorted(load_boards())
    board = _pick(boards, "Select board profile")
    if board is None:
        return 1

    ports = sorted(p.name for p in Path("/dev").glob("tty[A-Z]*") if "ttyS" not in p.name)
    console_port = _ask("Serial console port", ports[0] if ports else "")
    baud = _ask("Baud rate", "115200")

    roots = _ask("Remote dirs to scan for unverified builds", "zephyrproject")

    cfg_path.write_text(
        EXAMPLE_CONFIG.replace("build@build-server", host)
        .replace("zcore_ra8p1_cm85", board)
        .replace("/dev/ttyACM0", console_port or "/dev/ttyACM0")
        .replace("115200", baud or "115200")
        .replace("- zephyrproject/ra8p1_dual_core_app", f"- {roots}")
    )
    print(f"\nwrote {cfg_path}")
    print("next: 'west remote connect' once, then 'west remote builds'")
    return 0


# ------------------------------------------------------- bundles (new API)


def cmd_builds(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash import bundles

    try:
        items = bundles.list_bundles(cfg)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.filter:
        needle = args.filter.lower()
        items = [b for b in items if needle in (b.name + b.build_id).lower()]
    if not items:
        print(
            "No published bundles found. Run 'west remote build' or "
            "'west remote publish' on the server first."
        )
        return 0
    for b in items:
        flag = "" if b.success_known and b.success else "  (unverified)"
        commit = f"  {b.commit}" if b.commit else ""
        print(
            f"  {b.build_id:<40} {b.name:<20} {b.board or '?':<28} "
            f"{len(b.images)} img{commit}{flag}"
        )
    return 0


def cmd_apps(args):
    from zflash.lifecycle import apps

    return apps(_load(args))


def cmd_info(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash.lifecycle import info

    return info(cfg, args.selector, args.json)


def cmd_verify(args):
    cfg = _load(args)
    if not args.bundle:
        _need_host(cfg)
    from zflash.lifecycle import verify

    return verify(cfg, args.selector, args.bundle)


def cmd_prepare_debug(args):
    cfg = _load(args)
    if not args.bundle:
        _need_host(cfg)
    from zflash.debug import prepare_debug

    prepare_debug(cfg, args.selector, args.image, args.dest, args.bundle)
    return 0


def cmd_prune(args):
    cfg = _load(args)
    if args.remote:
        _need_host(cfg)
    from zflash.lifecycle import prune

    return prune(cfg, args.keep, args.remote, args.apply, args.yes)


def cmd_fetch(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash import bundles

    try:
        manifest = bundles.find_bundle(cfg, args.selector)
        path = bundles.fetch_bundle(cfg, manifest.build_id)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"fetched {manifest.build_id} -> {path}")
    return 0


def _choose_image_records(
    bundle_dir: Path,
    profile: BoardProfile,
    image_ids=None,
    all_images: bool = False,
):
    """Select logical images and their safe local paths."""
    data = json.loads((bundle_dir / "bundle.json").read_text())
    images = data.get("images", [])
    multi_image = data.get("multi_image", False)
    if not images:
        raise FileNotFoundError("bundle declares no images")
    if all_images:
        if not multi_image:
            raise ValueError("--all-images requires an explicit multi-image bundle")
        selected = images
    elif image_ids:
        if len(image_ids) > 1 and not multi_image:
            raise ValueError("multiple --image selections require a multi-image bundle")
        selected = []
        for image_id in image_ids:
            matches = [img for img in images if image_id in (img.get("id"), img["file"])]
            if len(matches) != 1:
                raise ValueError(f"image '{image_id}' is missing or ambiguous")
            if matches[0] not in selected:
                selected.append(matches[0])
    else:
        if multi_image:
            raise ValueError("multi-image bundle requires --image or --all-images")
        selected = [next((img for img in images if img["file"] == profile.artifact), None)]
        if selected[0] is None:
            selected = [
                next(
                    (
                        img
                        for suffix in (".hex", ".bin", ".elf", ".s19", ".img")
                        for img in images
                        if img["file"].endswith(suffix)
                    ),
                    images[0],
                )
            ]
    return [
        (img.get("id") or img["file"], bundle_image_path(bundle_dir, img["file"]))
        for img in selected
    ]


def cmd_flash(args):
    cfg = _load(args)
    profile = get_board(cfg.flash.board)
    image_ids = getattr(args, "image", None)
    all_images = getattr(args, "all_images", False)
    bundle_arg = getattr(args, "bundle", None)

    if args.local and (bundle_arg or all_images):
        print("--local cannot be combined with --bundle or --all-images", file=sys.stderr)
        return 1
    try:
        if args.local:
            artifact_path = Path(args.local).expanduser().resolve()
            if not artifact_path.is_file():
                raise FileNotFoundError(f"no such file: {artifact_path}")
            records = [("", artifact_path)]
            manifest = None
        elif bundle_arg:
            bundle_dir = Path(bundle_arg).expanduser().resolve()
            manifest = verify_bundle(bundle_dir)
            records = _choose_image_records(bundle_dir, profile, image_ids, all_images)
        else:
            _need_host(cfg)
            from zflash import bundles

            manifest = bundles.find_bundle(cfg, args.selector)
            bundle_dir = bundles.fetch_bundle(cfg, manifest.build_id)
            records = _choose_image_records(bundle_dir, profile, image_ids, all_images)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if manifest and manifest.flash_board and manifest.flash_board != profile.name:
        print(
            f"bundle requires flash board '{manifest.flash_board}', not '{profile.name}'",
            file=sys.stderr,
        )
        return 1
    if manifest and not (manifest.success_known and manifest.success):
        if not args.force_unverified:
            print(
                f"warning: bundle '{manifest.build_id}' has no verified "
                "successful-build record. Re-run with --force-unverified to flash."
            )
            return 1

    from zflash.flash import flash

    selected_ids = []
    artifact_paths = []
    for image_id, artifact_path in records:
        selected_ids.append(image_id)
        artifact_paths.append(artifact_path)
        step_profile = profile
        step_cfg = cfg.flash
        plan = profile.flash_plan.get(image_id, {})
        if plan.get("profile"):
            step_profile = get_board(plan["profile"])
        overrides = {
            key: value for key, value in plan.items() if key in step_profile.__dataclass_fields__
        }
        if overrides:
            step_profile = replace(step_profile, **overrides)
        if plan.get("probe"):
            step_cfg = replace(step_cfg, probe=plan["probe"])
        runner = plan.get("runner") or step_cfg.runner or step_profile.runner
        step_cfg = replace(step_cfg, runner=runner)
        print(f"flashing {image_id or artifact_path} -> {step_profile.name} ({runner})")
        rc = flash(step_profile, artifact_path, step_cfg, dry_run=args.dry_run)
        if rc != 0:
            return rc
    if not args.dry_run:
        _record_flash(cfg, artifact_paths, manifest, selected_ids)
        print("done.")
    if args.monitor and not args.dry_run:
        return cmd_monitor(args)
    return 0


def _record_flash(cfg, artifact_paths: List[Path], manifest, image_ids=None) -> None:
    state = cfg.storage_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    last = {
        "files": [str(path) for path in artifact_paths],
        "build_id": getattr(manifest, "build_id", None),
        "board": cfg.flash.board,
        "runner": cfg.flash.runner,
        "probe": cfg.flash.probe,
        "image_ids": image_ids or [],
        "direction": "local",
        "flashed_at": time.time(),
    }
    import json

    (state / "last_flash.json").write_text(json.dumps(last, indent=2))


def cmd_reflash(args):
    cfg = _load(args)
    state_dir = cfg.storage_dir / "state"
    states = []
    for filename in ("last_flash.json", "last_deploy.json"):
        path = state_dir / filename
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text())
        except (ValueError, OSError) as exc:
            print(f"error: cannot read {path}: {exc}", file=sys.stderr)
            return 1
        states.append((data.get("flashed_at", path.stat().st_mtime), path, data))
    if not states:
        print("no previous flash/deployment recorded", file=sys.stderr)
        return 1
    _, path, state = max(states, key=lambda item: item[0])

    if state.get("direction") == "server":
        from zflash.deploy import remote_flash_argv
        from zflash.monitor import monitor_for_app

        server = {
            "board": state["flash_board"],
            "runner": state.get("runner"),
            "probe": state.get("probe"),
        }
        command = remote_flash_argv(
            server,
            state["bundle"],
            state.get("images", []),
            state.get("all_images", False),
        )
        if args.dry_run:
            print(f"[dry-run] {command}")
            return 0
        _need_host(cfg)
        session.require_session(cfg)
        rc = subprocess.call(session.ssh_argv(cfg, command))
        if rc != 0:
            return rc
        state["flashed_at"] = time.time()
        path.write_text(json.dumps(state, indent=2))
        if args.monitor:
            location = args.monitor_location or state.get("monitor_location", "server")
            return monitor_for_app(cfg, state["app"], location)
        return 0

    files = state.get("files") or ([state["file"]] if state.get("file") else [])
    build_id = state.get("build_id")
    if not build_id and (len(files) != 1 or not Path(files[0]).is_file()):
        print("recorded raw artifact is unavailable", file=sys.stderr)
        return 1
    flash_args = argparse.Namespace(
        local=None if build_id else files[0],
        bundle=None,
        selector=build_id,
        image=state.get("image_ids", []),
        dry_run=args.dry_run,
        monitor=args.monitor,
        force_unverified=False,
        host=args.host,
        url=args.url,
        board=args.board or state.get("board"),
        runner=args.runner or state.get("runner"),
        probe=args.probe or state.get("probe"),
        project_dir=getattr(args, "project_dir", None),
    )
    return cmd_flash(flash_args)


# ------------------------------------------------------------- remote build


def _app_profile(cfg, name: str):
    app = cfg.applications.get(name)
    if app is None:
        known = ", ".join(sorted(cfg.applications)) or "(none configured)"
        raise KeyError(
            f"unknown application '{name}'. Configured: {known}. "
            "Add it under 'applications:' in your config."
        )
    required = ("workspace", "source_dir", "build_dir", "board")
    missing = [k for k in required if not app.get(k)]
    if missing:
        raise ValueError(f"application '{name}' missing keys: {', '.join(missing)}")
    return app


def cmd_build(args):
    cfg = _load(args)
    _need_host(cfg)
    if cfg.server.transport != "ssh":
        print("remote build requires ssh transport", file=sys.stderr)
        return 1
    session.require_session(cfg)

    app = _app_profile(cfg, args.app)
    if getattr(args, "sync", False):
        from zflash.sync import sync_app

        rc = sync_app(cfg, args.app)
        if rc != 0:
            print("source sync failed; remote build was not started", file=sys.stderr)
            return rc
    workspace = app["workspace"]
    source = app["source_dir"]
    # build_dir is relative to source_dir (e.g. "build" -> <app>/build)
    build_dir = f"{source}/{app['build_dir']}".replace("//", "/")
    board = args.remote_board or app["board"]
    extra = " ".join(shlex_quote(arg) for arg in app.get("extra_args", []))
    build_cmd = f"{shlex_quote(app.get('west', 'west'))} build -b {shlex_quote(board)}"
    pristine = getattr(args, "pristine", None) or app.get("pristine")
    if pristine:
        build_cmd += f" -p {shlex_quote(pristine)}"
    if getattr(args, "sysbuild", False) or app.get("sysbuild"):
        build_cmd += " --sysbuild"
    if getattr(args, "cmake_only", False) or app.get("cmake_only"):
        build_cmd += " --cmake-only"
    build_cmd += f" -d {shlex_quote(build_dir)} {shlex_quote(source)} {extra}".strip()

    remote_cmd = f"cd {shlex_quote(workspace)} && "
    if app.get("setup_command"):
        remote_cmd += f"{app['setup_command']} && "
    remote_cmd += build_cmd
    print(f"building {args.app} on {cfg.server.host} ...")
    print(f"$ {remote_cmd}")
    rc = subprocess.call(session.ssh_argv(cfg, remote_cmd))
    if rc != 0:
        print(f"remote build failed (rc={rc}); nothing was published or flashed")
        return rc

    published = _remote_publish(cfg, app, args.name or args.app, board)
    if not published:
        print("remote publish failed; nothing was flashed", file=sys.stderr)
        return 1
    print(f"published bundle: {published}")

    if args.flash:
        flash_args = argparse.Namespace(
            local=None,
            selector=published,
            dry_run=False,
            monitor=args.monitor,
            force_unverified=False,
            host=args.host,
            url=args.url,
            board=cfg.flash.board,
            runner=getattr(args, "runner", None),
            probe=getattr(args, "probe", None),
            project_dir=getattr(args, "project_dir", None),
        )
        return cmd_flash(flash_args)
    if args.monitor:
        return cmd_monitor(args)
    return 0


def cmd_deploy(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash.deploy import deploy

    return deploy(cfg, args)


def cmd_sync(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash.sync import sync_app

    return sync_app(cfg, args.app, args.dry_run, args.delete, args.yes)


def cmd_test(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash.testing import test_app

    return test_app(cfg, args)


def _remote_publish(cfg, app, name: str, board: str) -> Optional[str]:
    """Publish the remote build and return its exact build ID."""
    remote_cmd = (
        f"zflash publish --build-dir {shlex_quote(app['build_dir'])} "
        f"--name {shlex_quote(name)} "
        f"--board {shlex_quote(board)} "
        f"--flash-board {shlex_quote(cfg.flash.board)} "
        f"--publish-root {shlex_quote(cfg.server.publish_root)} "
        "--print-build-id"
    )
    probe = subprocess.run(
        session.ssh_argv(cfg, "command -v zflash"),
        capture_output=True,
        text=True,
    )
    if probe.returncode != 0 or not probe.stdout.strip():
        print(
            "error: 'zflash' not found on server — install it with "
            "'pip install zephyr-remote-flash'",
            file=sys.stderr,
        )
        return None
    # run inside the app dir so build_dir (relative to source_dir) resolves
    remote_cmd = f"cd {shlex_quote(app['workspace'] + '/' + app['source_dir'])} " f"&& {remote_cmd}"
    proc = subprocess.run(session.ssh_argv(cfg, remote_cmd), capture_output=True, text=True)
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    if proc.returncode != 0:
        return None
    lines = proc.stdout.strip().splitlines()
    build_id = lines[-1].strip() if lines else ""
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    if not build_id or any(c not in allowed for c in build_id):
        print("server returned an invalid build ID", file=sys.stderr)
        return None
    return build_id


def shlex_quote(s: str) -> str:
    import shlex

    return shlex.quote(str(s))


def cmd_publish(args):
    """Runs on the server machine: snapshot a build dir into a bundle."""
    from zflash.publish import publish_local

    build_dir = Path(args.build_dir).expanduser().resolve()
    publish_root = Path(args.publish_root).expanduser()
    if not publish_root.is_absolute():
        publish_root = Path.home() / publish_root
    image_map = None
    if args.image:
        image_map = {}
        for spec in args.image:
            image_id, separator, filename = spec.partition("=")
            if not separator or not image_id or not filename or image_id in image_map:
                print(f"invalid --image '{spec}'; expected unique ID=PATH", file=sys.stderr)
                return 1
            image_map[image_id] = Path(filename).expanduser().resolve()
    try:
        final = publish_local(
            build_dir,
            publish_root,
            name=args.name,
            board=args.board,
            flash_board=args.flash_board,
            runner=args.runner,
            success_known=not args.unverified,
            image_map=image_map,
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(final.name if args.print_build_id else f"published {final}")
    return 0


def cmd_install(args):
    """Verify and install an uploaded bundle on the server machine."""
    from zflash.publish import install_staged_bundle

    root = Path(args.publish_root).expanduser()
    if not root.is_absolute():
        root = Path.home() / root
    try:
        final = install_staged_bundle(Path(args.bundle_dir).expanduser(), root)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(final.name if args.print_build_id else f"installed {final}")
    return 0


# ------------------------------------------------------------- legacy (zflash)


def cmd_init(args):
    path = USER_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not args.force:
        print(f"{path} already exists (use --force to overwrite)")
        return 1
    path.write_text(EXAMPLE_CONFIG)
    print(f"wrote {path} — prefer 'west remote setup' for guided config")
    return 0


def cmd_boards(args):
    profiles = load_boards()
    for p in sorted(profiles.values(), key=lambda p: p.name):
        print(f"  {p.name:<24} {p.runner:<7} {p.description}")
    print(f"\nAdd your own in ~/.config/zflash/boards.d/*.yaml or ./zflash.boards.yaml")
    return 0


def cmd_list(args):
    """Legacy: list raw files in workspace build dirs (unverified)."""
    cfg = _load(args)
    _need_host(cfg)
    from zflash.transfer import list_artifacts

    try:
        artifacts = _filter(list_artifacts(cfg), args.filter)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not artifacts:
        print("No artifacts found.")
        return 0
    width = max(len(a.display_name) for a in artifacts)
    for a in artifacts:
        print(f"  {a.display_name:<{width}}  {_size_str(a.size):>9}  {a.age()}")
    print(
        "\n(unverified workspace scan — prefer 'west remote builds' for "
        "published, checksummed bundles)"
    )
    return 0


def _resolve_artifact(cfg, name: Optional[str], artifact: Optional[str]) -> Optional[Artifact]:
    from zflash.transfer import list_artifacts

    artifacts = _filter(list_artifacts(cfg), name)
    if artifact:
        artifacts = [a for a in artifacts if a.filename == artifact]
        if not artifacts:
            print(f"no artifact named '{artifact}'", file=sys.stderr)
            return None
    if not artifacts:
        print("No artifacts found.", file=sys.stderr)
        return None
    return _pick_artifact(artifacts)


def cmd_pull(args):
    """Legacy: download raw artifact files (unverified)."""
    cfg = _load(args)
    _need_host(cfg)
    from zflash.transfer import pull

    artifact = _resolve_artifact(cfg, args.name, args.artifact)
    if artifact is None:
        return 1
    try:
        path = pull(cfg, artifact, cfg.storage_dir / "artifacts" / artifact.remote_dir)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"pulled {path} (unverified — prefer 'west remote fetch')")
    return 0


# --------------------------------------------------------------- monitor/etc


def cmd_monitor(args):
    cfg = _load(args)
    from zflash import monitor

    if getattr(args, "remote", False):
        return monitor.remote_monitor(
            cfg,
            getattr(args, "app", None),
            getattr(args, "port", None),
            getattr(args, "baud", None),
        )
    port = getattr(args, "port", None) or cfg.console.port
    baud = getattr(args, "baud", None) or cfg.console.baud
    return monitor.local_monitor(port, baud)


def cmd_console(args):
    return cmd_monitor(args)


def cmd_serve(args):
    from zflash.server import serve

    roots = [Path(r).expanduser() for r in args.roots]
    return serve(roots, host=args.bind, port=args.port)


def cmd_doctor(args):
    cfg = _load(args)
    _need_host(cfg)
    from zflash.diagnostics import doctor

    return doctor(cfg, args.deep, args.app)


# -------------------------------------------------------------------- parser


def build_parser(prog: str = "zflash") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="Build on a remote server machine and flash a locally attached devkit.",
    )
    p.add_argument("--version", action="version", version=f"{prog} {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")

    def common(sp):
        sp.add_argument("--host", help="SSH host (overrides config)")
        sp.add_argument("--url", help="HTTP bundle service URL (overrides config)")
        sp.add_argument("-b", "--board", help="board profile (overrides config)")
        sp.add_argument("--probe", help="probe serial/UID/ip override")

    # --- session ---
    sp = sub.add_parser("connect", help="open a reusable SSH session")
    common(sp)
    sp.set_defaults(func=cmd_connect)

    sp = sub.add_parser("disconnect", help="close the SSH session")
    common(sp)
    sp.set_defaults(func=cmd_disconnect)

    sp = sub.add_parser("status", help="show connection/session status")
    common(sp)
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("setup", help="interactive configuration wizard")
    sp.set_defaults(func=cmd_setup)

    # --- bundles ---
    sp = sub.add_parser("builds", help="list published build bundles")
    common(sp)
    sp.add_argument("filter", nargs="?", help="substring filter")
    sp.set_defaults(func=cmd_builds)

    sp = sub.add_parser("apps", help="list configured application profiles")
    sp.set_defaults(func=cmd_apps)

    sp = sub.add_parser("info", help="show published bundle metadata")
    common(sp)
    sp.add_argument("selector", nargs="?", default="latest")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("verify", help="verify a remote or local bundle")
    common(sp)
    sp.add_argument("selector", nargs="?", default="latest")
    sp.add_argument("--bundle", help="verify this local bundle directory")
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("prepare-debug", help="stage a verified ELF for VS Code")
    common(sp)
    sp.add_argument("selector", nargs="?", default="latest")
    sp.add_argument("--image", help="logical image ID/file containing the ELF")
    sp.add_argument("--dest", default=".zflash/debug")
    sp.add_argument("--bundle", help="use this local bundle instead of the server")
    sp.set_defaults(func=cmd_prepare_debug)

    sp = sub.add_parser("prune", help="dry-run-first bundle retention")
    common(sp)
    sp.add_argument("--keep", type=int, default=10)
    sp.add_argument("--remote", action="store_true", help="prune server bundles")
    sp.add_argument("--apply", action="store_true", help="actually delete selected bundles")
    sp.add_argument("--yes", action="store_true", help="confirm remote --apply")
    sp.set_defaults(func=cmd_prune)

    sp = sub.add_parser("fetch", help="download a verified build bundle")
    common(sp)
    sp.add_argument(
        "selector", nargs="?", default="latest", help="build id, name substring, or 'latest'"
    )
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("flash", help="fetch a bundle (or --local) and flash")
    common(sp)
    sp.add_argument("selector", nargs="?", default=None, help="build id/name; default 'latest'")
    sp.add_argument("-l", "--local", help="flash a local file, skip the server")
    sp.add_argument("--bundle", help="flash a verified local bundle directory")
    sp.add_argument(
        "--image", action="append", default=[], help="logical image ID/file to flash (repeatable)"
    )
    sp.add_argument(
        "--all-images",
        action="store_true",
        help="flash every image in an explicit multi-image bundle",
    )
    sp.add_argument(
        "-r", "--runner", choices=["jlink", "pyocd", "blhost"], help="override the board's runner"
    )
    sp.add_argument(
        "-n", "--dry-run", action="store_true", help="print probe commands without executing"
    )
    sp.add_argument("--monitor", action="store_true", help="open serial console after flashing")
    sp.add_argument(
        "--force-unverified",
        action="store_true",
        help="flash a bundle without a verified success record",
    )
    sp.set_defaults(func=cmd_flash)

    sp = sub.add_parser("reflash", help="repeat the last exact local/server flash")
    common(sp)
    sp.add_argument("-r", "--runner", choices=["jlink", "pyocd", "blhost"])
    sp.add_argument("-n", "--dry-run", action="store_true")
    sp.add_argument("--monitor", action="store_true")
    sp.add_argument("--monitor-location", choices=["server", "local"])
    sp.set_defaults(func=cmd_reflash)

    # --- remote build / server ---
    sp = sub.add_parser("build", help="run a configured remote west build")
    common(sp)
    sp.add_argument("app", help="application profile name")
    sp.add_argument("-n", "--name", help="bundle name (default: app name)")
    sp.add_argument("--remote-board", dest="remote_board", help="override remote build board")
    sp.add_argument("--flash", action="store_true", help="flash the published bundle afterwards")
    sp.add_argument("--monitor", action="store_true", help="open serial console afterwards")
    sp.add_argument("--sync", action="store_true", help="sync local source first")
    sp.add_argument("--pristine", nargs="?", const="always", choices=["auto", "always", "never"])
    sp.add_argument("--sysbuild", action="store_true")
    sp.add_argument("--cmake-only", action="store_true")
    sp.add_argument("-r", "--runner", choices=["jlink", "pyocd", "blhost"])
    sp.set_defaults(func=cmd_build)

    sp = sub.add_parser("sync", help="sync an application's local source to the server")
    common(sp)
    sp.add_argument("app")
    sp.add_argument("-n", "--dry-run", action="store_true")
    sp.add_argument(
        "--delete", action="store_true", help="allow deletion of remote files absent locally"
    )
    sp.add_argument(
        "--yes", action="store_true", help="confirm --delete; required for non-dry-run deletion"
    )
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("test", help="run remote Twister tests")
    common(sp)
    sp.add_argument("app")
    sp.add_argument("--sync", action="store_true")
    sp.add_argument("--build-only", action="store_true")
    sp.add_argument("--fetch-report", action="store_true")
    sp.add_argument("--scenario", help="Twister scenario ID")
    sp.add_argument("--extra-arg", action="append", default=[])
    sp.add_argument("-n", "--dry-run", action="store_true")
    sp.set_defaults(func=cmd_test)

    sp = sub.add_parser("deploy", help="build locally and flash on the server")
    common(sp)
    sp.add_argument("app", help="application profile name")
    sp.add_argument(
        "--skip-build", action="store_true", help="reuse the configured local build output"
    )
    sp.add_argument(
        "--monitor", action="store_true", help="monitor the configured local/server UART afterwards"
    )
    sp.add_argument("--monitor-location", choices=["server", "local"])
    sp.add_argument(
        "--image", action="append", default=[], help="logical image ID/file to flash (repeatable)"
    )
    sp.add_argument("--all-images", action="store_true")
    sp.add_argument("--pristine", nargs="?", const="always", choices=["auto", "always", "never"])
    sp.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="print the complete deployment without executing it",
    )
    sp.set_defaults(func=cmd_deploy)

    sp = sub.add_parser(
        "publish", help="snapshot a build dir as a bundle " "(run on the server machine)"
    )
    sp.add_argument("--build-dir", required=True)
    sp.add_argument("--publish-root", default=".zflash/published")
    sp.add_argument("--name", required=True)
    sp.add_argument("--board", default="")
    sp.add_argument("--flash-board", default="")
    sp.add_argument("--runner", default="")
    sp.add_argument("--print-build-id", action="store_true")
    sp.add_argument(
        "--image", action="append", default=[], help="multi-image mapping ID=PATH (repeatable)"
    )
    sp.add_argument("--unverified", action="store_true", help="mark success as unknown")
    sp.set_defaults(func=cmd_publish)

    sp = sub.add_parser("install", help="verify/install a staged bundle (server)")
    sp.add_argument("--bundle-dir", required=True)
    sp.add_argument("--publish-root", default=".zflash/published")
    sp.add_argument("--print-build-id", action="store_true")
    sp.set_defaults(func=cmd_install)

    sp = sub.add_parser("serve", help="run the bundle service (server machine)")
    sp.add_argument("roots", nargs="+", help="publish roots to serve")
    sp.add_argument(
        "--bind", default="127.0.0.1", help="bind address (default loopback; use SSH forwarding)"
    )
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_serve)

    # --- misc ---
    sp = sub.add_parser("monitor", help="open a local or server serial console")
    sp.add_argument("--remote", action="store_true", help="stream the server UART over SSH")
    sp.add_argument("--app", help="application profile for server UART settings")
    sp.add_argument("--port")
    sp.add_argument("--baud", type=int, default=None)
    sp.set_defaults(func=cmd_monitor)

    sp = sub.add_parser("doctor", help="check tools, config, and session")
    common(sp)
    sp.add_argument("--deep", action="store_true", help="validate configured workflows")
    sp.add_argument("--app", help="limit deep application checks to this profile")
    sp.set_defaults(func=cmd_doctor)

    # --- legacy aliases ---
    sp = sub.add_parser("init", help="write an example config file (legacy)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("boards", help="list board profiles")
    sp.set_defaults(func=cmd_boards)

    sp = sub.add_parser("list", help="legacy: scan raw build files (unverified)")
    common(sp)
    sp.add_argument("filter", nargs="?")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("pull", help="legacy: download raw files (unverified)")
    common(sp)
    sp.add_argument("name", nargs="?")
    sp.add_argument("-a", "--artifact")
    sp.set_defaults(func=cmd_pull)

    sp = sub.add_parser("console", help="alias for 'monitor'")
    sp.add_argument("--port")
    sp.add_argument("--baud", type=int, default=None)
    sp.set_defaults(func=cmd_console)

    return p


def main(argv: Optional[List[str]] = None, prog: str = "zflash") -> int:
    args = build_parser(prog).parse_args(argv)
    if not getattr(args, "func", None):
        build_parser(prog).print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, FileNotFoundError, RuntimeError, session.SessionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def remote_main(argv: Optional[List[str]] = None) -> int:
    """Entry point used by `west remote ...`."""
    return main(argv, prog="west remote")


if __name__ == "__main__":
    raise SystemExit(main())
