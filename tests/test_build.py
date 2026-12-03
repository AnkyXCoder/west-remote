# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import argparse

from zflash import cli
from zflash.config import Config, ServerConfig


def _args():
    return argparse.Namespace(
        app="gpio",
        name=None,
        remote_board=None,
        host=None,
        url=None,
        board=None,
        runner=None,
        probe=None,
        project_dir=None,
        flash=True,
        monitor=False,
    )


def _cfg():
    return Config(
        server=ServerConfig(host="build@server"),
        applications={
            "gpio": {
                "workspace": "zephyrproject",
                "source_dir": "apps/gpio",
                "build_dir": "build",
                "board": "board_target",
                "extra_args": [],
            }
        },
    )


def test_build_publish_failure_never_flashes(monkeypatch):
    cfg = _cfg()
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(cli.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: 0)
    monkeypatch.setattr(cli, "_remote_publish", lambda *args: None)

    def unexpected_flash(args):
        raise AssertionError("flash must not run after publish failure")

    monkeypatch.setattr(cli, "cmd_flash", unexpected_flash)
    assert cli.cmd_build(_args()) == 1


def test_build_flashes_exact_published_id(monkeypatch):
    cfg = _cfg()
    selected = []
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(cli.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: 0)
    monkeypatch.setattr(cli, "_remote_publish", lambda *args: "gpio-20261202-abcdef")
    monkeypatch.setattr(cli, "cmd_flash", lambda args: selected.append(args.selector) or 0)

    assert cli.cmd_build(_args()) == 0
    assert selected == ["gpio-20261202-abcdef"]
