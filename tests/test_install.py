# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

import pytest

from zflash.manifest import MANIFEST_NAME
from zflash.publish import install_staged_bundle, publish_local


def _bundle(tmp_path):
    zephyr = tmp_path / "app" / "build" / "zephyr"
    zephyr.mkdir(parents=True)
    (zephyr / "zephyr.hex").write_bytes(b":020000040000FA\n")
    return publish_local(tmp_path / "app" / "build", tmp_path / "local", name="gpio")


def test_install_verifies_and_moves_bundle(tmp_path):
    staged = _bundle(tmp_path)
    root = tmp_path / "server"
    final = install_staged_bundle(staged, root)

    assert final == root / staged.name
    assert (final / MANIFEST_NAME).is_file()
    assert (final / "zephyr.hex").is_file()


def test_install_rejects_corruption(tmp_path):
    staged = _bundle(tmp_path)
    (staged / "zephyr.hex").write_bytes(b"corrupted")

    with pytest.raises(ValueError, match="checksum"):
        install_staged_bundle(staged, tmp_path / "server")
    assert not (tmp_path / "server" / staged.name).exists()
