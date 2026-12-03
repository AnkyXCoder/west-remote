# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import argparse
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from zflash import bundles, cli
from zflash.config import Config, FlashConfig, ServerConfig
from zflash.debug import prepare_debug
from zflash.manifest import BundleManifest
from zflash.publish import publish_local
from zflash.server import _Handler


def _multi_bundle(tmp_path):
    sources = {}
    for image_id, suffix in (("cm85", ".elf"), ("cm33", ".hex")):
        directory = tmp_path / image_id
        directory.mkdir()
        source = directory / f"zephyr{suffix}"
        source.write_bytes(image_id.encode())
        sources[image_id] = source
    build = tmp_path / "build"
    build.mkdir()
    return publish_local(
        build,
        tmp_path / "published",
        name="dual",
        board="dual_target",
        flash_board="zcore_ra8p1_dual",
        image_map=sources,
    )


def test_multi_image_paths_and_explicit_selection(tmp_path):
    bundle = _multi_bundle(tmp_path)
    manifest = BundleManifest.from_json((bundle / "bundle.json").read_text())

    assert manifest.multi_image
    assert [image.id for image in manifest.images] == ["cm85", "cm33"]
    assert len({image.file for image in manifest.images}) == 2
    profile = cli.get_board("zcore_ra8p1_dual")
    with pytest.raises(ValueError, match="--image or --all-images"):
        cli._choose_image_records(bundle, profile)
    records = cli._choose_image_records(bundle, profile, all_images=True)
    assert [image_id for image_id, _ in records] == ["cm85", "cm33"]
    assert all(path.is_file() for _, path in records)


def test_multi_image_dry_run_uses_flash_plan_and_stops_on_failure(tmp_path, monkeypatch):
    bundle = _multi_bundle(tmp_path)
    cfg = Config(flash=FlashConfig(board="zcore_ra8p1_dual"), storage_dir=tmp_path)
    calls = []

    def failing_flash(profile, artifact, flash_cfg, dry_run=False):
        calls.append(profile.name)
        return 4

    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr("zflash.flash.flash", failing_flash)
    args = argparse.Namespace(
        local=None,
        bundle=str(bundle),
        selector=None,
        image=[],
        all_images=True,
        dry_run=True,
        monitor=False,
        force_unverified=False,
        host=None,
        url=None,
        board=None,
        runner=None,
        probe=None,
        project_dir=None,
    )

    assert cli.cmd_flash(args) == 4
    assert calls == ["zcore_ra8p1_cm85"]


def test_multi_image_http_roundtrip(tmp_path):
    bundle = _multi_bundle(tmp_path)
    handler = type("H", (_Handler,), {"roots": [bundle.parent.resolve()]})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = Config(
            server=ServerConfig(
                transport="http",
                http_url=f"http://127.0.0.1:{server.server_address[1]}",
            ),
            storage_dir=tmp_path / "cache",
        )
        destination = bundles.fetch_bundle(cfg, bundle.name)
        assert (destination / "images" / "cm85" / "zephyr.elf").read_bytes() == b"cm85"
        assert (destination / "images" / "cm33" / "zephyr.hex").read_bytes() == b"cm33"
    finally:
        server.shutdown()
        thread.join()


def test_prepare_debug_copies_exact_verified_elf(tmp_path):
    bundle = _multi_bundle(tmp_path)
    destination = tmp_path / "debug"

    target = prepare_debug(Config(), "latest", "cm85", str(destination), str(bundle))

    assert target == destination / "zephyr.elf"
    assert target.read_bytes() == b"cm85"
    metadata = json.loads((destination / "source.json").read_text())
    assert metadata["build_id"] == bundle.name
    assert metadata["image_id"] == "cm85"


def test_prepare_debug_rejects_ambiguous_elf(tmp_path):
    bundle = _multi_bundle(tmp_path)
    data = json.loads((bundle / "bundle.json").read_text())
    second = dict(data["images"][0])
    second["id"] = "other"
    second["file"] = "images/cm33/other.elf"
    data["images"].append(second)
    (bundle / "images" / "cm33" / "other.elf").write_bytes(b"cm85")
    (bundle / "bundle.json").write_text(json.dumps(data))

    with pytest.raises(ValueError, match="multiple/no ELF"):
        prepare_debug(Config(), "latest", dest=str(tmp_path / "debug"), bundle=str(bundle))
