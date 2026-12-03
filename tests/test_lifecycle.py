# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import argparse

import pytest

from zflash import cli, diagnostics, lifecycle
from zflash.config import Config, ServerConfig, _merge
from zflash.manifest import MANIFEST_NAME, BundleManifest, image_for


def _cached_bundle(root, build_id, published_at):
    path = root / build_id
    path.mkdir(parents=True)
    image_path = path / "zephyr.hex"
    image_path.write_bytes(b":020000040000FA\n")
    manifest = BundleManifest(
        build_id=build_id,
        name="gpio",
        success=True,
        success_known=True,
        published_at=published_at,
        images=[image_for(image_path)],
    )
    (path / MANIFEST_NAME).write_text(manifest.to_json())
    return manifest


def test_prune_is_dry_run_until_apply(tmp_path):
    cfg = Config(storage_dir=tmp_path / "cache")
    root = cfg.storage_dir / "bundles"
    for index in range(3):
        _cached_bundle(root, f"build-{index}", index + 1)

    assert lifecycle.prune(cfg, keep=1) == 0
    assert len(list(root.iterdir())) == 3
    assert lifecycle.prune(cfg, keep=1, apply=True) == 0
    assert [path.name for path in root.iterdir()] == ["build-2"]


def test_remote_prune_apply_requires_yes(tmp_path, monkeypatch):
    cfg = Config(server=ServerConfig(host="server"), storage_dir=tmp_path)
    manifests = [_cached_bundle(tmp_path, f"remote-{index}", index) for index in range(2)]
    monkeypatch.setattr(lifecycle.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(lifecycle.bundles, "list_bundles", lambda cfg: manifests)

    with pytest.raises(ValueError, match="--apply --yes"):
        lifecycle.prune(cfg, keep=1, remote=True, apply=True)


def test_reflash_uses_recorded_exact_build(tmp_path, monkeypatch):
    cfg = Config(storage_dir=tmp_path)
    state = cfg.storage_dir / "state"
    state.mkdir(parents=True)
    (state / "last_flash.json").write_text(
        '{"build_id":"exact-123","files":["missing"],"board":"b1","direction":"local"}'
    )
    selected = []
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(cli, "cmd_flash", lambda args: selected.append(args.selector) or 0)
    args = argparse.Namespace(
        dry_run=False,
        monitor=False,
        monitor_location=None,
        host=None,
        url=None,
        board=None,
        runner=None,
        probe=None,
        project_dir=None,
    )

    assert cli.cmd_reflash(args) == 0
    assert selected == ["exact-123"]


def test_server_reflash_dry_run_does_not_connect(tmp_path, monkeypatch, capsys):
    cfg = Config(storage_dir=tmp_path)
    state = cfg.storage_dir / "state"
    state.mkdir(parents=True)
    (state / "last_deploy.json").write_text(
        '{"direction":"server","app":"gpio","build_id":"exact-9",'
        '"bundle":".zflash/published/exact-9","flash_board":"b1",'
        '"images":["main"],"monitor_location":"server"}'
    )
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(
        cli.session,
        "require_session",
        lambda cfg: (_ for _ in ()).throw(AssertionError()),
    )
    args = argparse.Namespace(
        dry_run=True,
        monitor=False,
        monitor_location=None,
        host=None,
        url=None,
        board=None,
        runner=None,
        probe=None,
    )

    assert cli.cmd_reflash(args) == 0
    assert ".zflash/published/exact-9" in capsys.readouterr().out


def test_unknown_config_key_is_rejected():
    with pytest.raises(ValueError, match="unknown server keys"):
        _merge(ServerConfig(), {"hosst": "server"}, "server")


def test_deep_doctor_fails_without_session(monkeypatch, capsys):
    cfg = Config(server=ServerConfig(host="server"))
    monkeypatch.setattr(diagnostics.session, "status", lambda cfg: "not connected")
    monkeypatch.setattr(diagnostics.session, "is_connected", lambda cfg: False)

    assert diagnostics.doctor(cfg, deep=True) == 1
    assert "SSH session" in capsys.readouterr().out
