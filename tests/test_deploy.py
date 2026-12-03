# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import argparse
import json

import pytest

from zflash import deploy as deployment
from zflash import monitor
from zflash.config import Config, ConsoleConfig, ServerConfig


def _cfg(tmp_path):
    source = tmp_path / "app"
    source.mkdir()
    return Config(
        server=ServerConfig(host="flash@server"),
        remote_console=ConsoleConfig(port="/dev/ttyS9", baud=57600),
        storage_dir=tmp_path / "cache",
        applications={
            "gpio": {
                "local_build": {
                    "workspace": str(tmp_path),
                    "source_dir": "app",
                    "build_dir": "build/gpio",
                    "board": "target_board",
                    "west": "west",
                    "extra_args": [],
                },
                "server_flash": {
                    "board": "flash_profile",
                    "runner": "jlink",
                    "monitor_location": "server",
                    "console": {"port": "/dev/ttyACM9", "baud": 230400},
                },
            }
        },
    )


def _args(**overrides):
    values = {
        "app": "gpio",
        "skip_build": False,
        "monitor": False,
        "monitor_location": None,
        "image": [],
        "pristine": None,
        "dry_run": False,
        "board": None,
        "runner": None,
        "probe": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def test_deploy_dry_run_has_no_side_effects(tmp_path, monkeypatch, capsys):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(
        deployment, "preflight_server", lambda cfg: (_ for _ in ()).throw(AssertionError())
    )
    monkeypatch.setattr(
        deployment.subprocess,
        "call",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
    )

    assert deployment.deploy(cfg, _args(dry_run=True, monitor=True)) == 0
    out = capsys.readouterr().out
    assert "west build" in out
    assert "zflash flash --bundle" in out
    assert "monitor server UART" in out


def test_local_build_failure_never_uploads(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(deployment, "preflight_server", lambda cfg: None)
    monkeypatch.setattr(deployment.subprocess, "call", lambda *a, **k: 17)
    monkeypatch.setattr(
        deployment,
        "publish_local",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
    )

    assert deployment.deploy(cfg, _args()) == 17


def test_upload_failure_never_flashes(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(deployment, "preflight_server", lambda cfg: None)
    monkeypatch.setattr(deployment, "publish_local", lambda *a, **k: tmp_path / "gpio-id")
    monkeypatch.setattr(
        deployment,
        "upload_bundle",
        lambda *a: (_ for _ in ()).throw(RuntimeError("upload failed")),
    )
    monkeypatch.setattr(
        deployment.subprocess,
        "call",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
    )

    with pytest.raises(RuntimeError, match="upload failed"):
        deployment.deploy(cfg, _args(skip_build=True))


def test_successful_server_flash_records_and_monitors(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monitored = []
    monkeypatch.setattr(deployment, "preflight_server", lambda cfg: None)
    monkeypatch.setattr(deployment, "publish_local", lambda *a, **k: tmp_path / "gpio-id")
    monkeypatch.setattr(deployment, "upload_bundle", lambda *a: ".zflash/published/gpio-id")
    monkeypatch.setattr(deployment.subprocess, "call", lambda *a, **k: 0)
    monkeypatch.setattr(
        deployment, "monitor_for_app", lambda cfg, app, location: monitored.append(location) or 0
    )

    assert deployment.deploy(cfg, _args(skip_build=True, monitor=True)) == 0
    assert monitored == ["server"]
    history = json.loads((cfg.storage_dir / "state" / "last_deploy.json").read_text())
    assert history["build_id"] == "gpio-id"
    assert history["direction"] == "server"


def test_server_flash_failure_does_not_monitor(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(deployment, "preflight_server", lambda cfg: None)
    monkeypatch.setattr(deployment, "publish_local", lambda *a, **k: tmp_path / "gpio-id")
    monkeypatch.setattr(deployment, "upload_bundle", lambda *a: ".zflash/published/gpio-id")
    monkeypatch.setattr(deployment.subprocess, "call", lambda *a, **k: 9)
    monkeypatch.setattr(
        deployment,
        "monitor_for_app",
        lambda *a: (_ for _ in ()).throw(AssertionError()),
    )

    assert deployment.deploy(cfg, _args(skip_build=True, monitor=True)) == 9


def test_multi_image_deploy_requires_image_map(tmp_path):
    cfg = _cfg(tmp_path)
    with pytest.raises(ValueError, match="local_build.image_map"):
        deployment.deploy(cfg, _args(skip_build=True, all_images=True))


def test_remote_monitor_uses_application_uart(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    calls = []
    monkeypatch.setattr(monitor.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(monitor.subprocess, "call", lambda argv: calls.append(argv) or 0)

    assert monitor.remote_monitor(cfg, "gpio") == 0
    assert "/dev/ttyACM9" in calls[0][-1]
    assert "230400" in calls[0][-1]


def test_local_monitor_location_uses_local_console(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    cfg.console = ConsoleConfig(port="/dev/ttyLOCAL", baud=9600)
    selected = []
    monkeypatch.setattr(
        monitor, "local_monitor", lambda port, baud: selected.append((port, baud)) or 0
    )

    assert monitor.monitor_for_app(cfg, "gpio", "local") == 0
    assert selected == [("/dev/ttyLOCAL", 9600)]
