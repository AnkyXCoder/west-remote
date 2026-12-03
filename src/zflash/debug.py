# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Prepare verified bundle ELF files at stable paths for editor debuggers."""

import json
import shutil
from pathlib import Path
from typing import Optional

from zflash import bundles
from zflash.config import Config
from zflash.manifest import bundle_image_path, verify_bundle


def prepare_debug(
    cfg: Config,
    selector: str,
    image_id: Optional[str] = None,
    dest: str = ".zflash/debug",
    bundle: str = "",
) -> Path:
    if bundle:
        bundle_dir = Path(bundle).expanduser().resolve()
        manifest = verify_bundle(bundle_dir)
    else:
        manifest = bundles.find_bundle(cfg, selector)
        bundle_dir = bundles.fetch_bundle(cfg, manifest.build_id)
        verify_bundle(bundle_dir)

    if image_id:
        matches = [image for image in manifest.images if image_id in (image.id, image.file)]
        if len(matches) != 1:
            raise ValueError(f"debug image '{image_id}' is missing or ambiguous")
        image = matches[0]
    else:
        elf_images = [image for image in manifest.images if image.file.endswith(".elf")]
        if len(elf_images) != 1:
            raise ValueError("bundle has multiple/no ELF images; specify --image")
        image = elf_images[0]
    if not image.file.endswith(".elf"):
        raise ValueError(f"debug image '{image.id or image.file}' is not an ELF file")

    source = bundle_image_path(bundle_dir, image.file)
    destination = Path(dest).expanduser()
    if not destination.is_absolute():
        destination = Path.cwd() / destination
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "zephyr.elf"
    temporary = destination / ".zephyr.elf.tmp"
    shutil.copy2(source, temporary)
    temporary.replace(target)

    metadata = {
        "build_id": manifest.build_id,
        "image_id": image.id or image.file,
        "file": image.file,
        "sha256": image.sha256,
        "source_bundle": str(bundle_dir),
    }
    metadata_tmp = destination / ".source.json.tmp"
    metadata_tmp.write_text(json.dumps(metadata, indent=2))
    metadata_tmp.replace(destination / "source.json")
    print(f"debug ELF: {target}")
    return target
