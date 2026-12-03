# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import argparse

from zflash import testing
from zflash.config import Config, ServerConfig


def _cfg():
    return Config(
        server=ServerConfig(host="build@server"),
        applications={
            "gpio": {
                "workspace": "zephyrproject",
                "source_dir": "apps/gpio",
                "build_dir": "build",
                "board": "target_board",
                "test": {"extra_args": ["--inline-logs"]},
            }
        },
    )


def _args(**overrides):
    values = {
        "app": "gpio",
        "sync": False,
        "build_only": True,
        "fetch_report": False,
        "scenario": None,
        "extra_arg": [],
        "dry_run": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def test_twister_dry_run_has_no_side_effects(capsys, monkeypatch):
    monkeypatch.setattr(
        testing.session,
        "require_session",
        lambda cfg: (_ for _ in ()).throw(AssertionError()),
    )

    assert testing.test_app(_cfg(), _args(dry_run=True)) == 0
    out = capsys.readouterr().out
    assert "west twister" in out
    assert "--build-only" in out
    assert "--inline-logs" in out


def test_twister_fetches_failure_logs_and_preserves_rc(monkeypatch):
    calls = []
    monkeypatch.setattr(testing.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(testing.subprocess, "call", lambda argv: calls.append(argv) or 7)
    reports = []
    monkeypatch.setattr(testing, "fetch_reports", lambda cfg, app, out: reports.append(out))

    assert testing.test_app(_cfg(), _args(fetch_report=True)) == 7
    assert len(calls) == 1
    assert reports == ["twister-out/gpio"]


def test_report_failure_does_not_mask_twister_failure(monkeypatch):
    monkeypatch.setattr(testing.session, "require_session", lambda cfg: None)
    monkeypatch.setattr(testing.subprocess, "call", lambda argv: 7)
    monkeypatch.setattr(
        testing,
        "fetch_reports",
        lambda *args: (_ for _ in ()).throw(RuntimeError("report unavailable")),
    )

    assert testing.test_app(_cfg(), _args(fetch_report=True)) == 7
