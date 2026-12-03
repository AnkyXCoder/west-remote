# Copyright (c) 2025 eInfochips
# SPDX-License-Identifier: Apache-2.0

"""Versioned build-bundle manifests: metadata + per-file SHA-256 digests."""

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

MANIFEST_NAME = "bundle.json"
SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = {1, 2}


@dataclass
class BundleImage:
    file: str  # safe relative filename inside the bundle directory
    sha256: str
    size: int
    id: str = ""  # logical image identifier; defaults to file for v1 bundles
    core: str = ""
    # Optional deployment hints; absent values stay unknown.
    load_addr: Optional[str] = None
    runner_hint: Optional[str] = None


@dataclass
class BundleManifest:
    build_id: str
    name: str  # short application/build label
    schema: int = SCHEMA_VERSION
    app: str = ""
    board: str = ""  # Zephyr build target
    flash_board: str = ""  # local/server zflash board profile
    core: str = ""
    success: bool = False
    success_known: bool = False
    commit: Optional[str] = None
    dirty: Optional[bool] = None
    published_at: float = field(default_factory=time.time)
    runner: str = ""
    multi_image: bool = False
    images: List[BundleImage] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "BundleManifest":
        data = json.loads(text)
        if not isinstance(data, dict) or data.get("schema") not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"unsupported bundle schema in {MANIFEST_NAME}")
        try:
            images = [BundleImage(**img) for img in data.get("images", [])]
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid images in {MANIFEST_NAME}: {exc}") from exc
        for image in images:
            if not image.id:
                image.id = image.file
        allowed = set(cls.__dataclass_fields__) - {"images"}
        kwargs = {k: v for k, v in data.items() if k in allowed}
        kwargs["images"] = images
        return cls(**kwargs)


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def image_for(
    path: Path, *, filename: Optional[str] = None, image_id: str = "", **kwargs: Any
) -> BundleImage:
    filename = filename or path.name
    return BundleImage(
        file=filename,
        sha256=sha256_file(path),
        size=path.stat().st_size,
        id=image_id or filename,
        **kwargs,
    )


def verify_file(path: Path, image: BundleImage) -> bool:
    return (
        path.is_file() and path.stat().st_size == image.size and sha256_file(path) == image.sha256
    )


def bundle_image_path(bundle_dir: Path, filename: str) -> Path:
    """Resolve a declared image without allowing paths outside the bundle."""
    relative = Path(filename)
    if not filename or relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"unsafe bundle image path '{filename}'")
    root = bundle_dir.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"unsafe bundle image path '{filename}'")
    return path


def verify_bundle(bundle_dir: Path) -> BundleManifest:
    """Load a local bundle and verify every declared image."""
    bundle_dir = Path(bundle_dir)
    manifest = BundleManifest.from_json((bundle_dir / MANIFEST_NAME).read_text())
    if not manifest.images:
        raise ValueError(f"bundle '{manifest.build_id}' declares no images")
    for image in manifest.images:
        if not verify_file(bundle_image_path(bundle_dir, image.file), image):
            raise ValueError(
                f"checksum mismatch for '{image.file}' in bundle '{manifest.build_id}'"
            )
    return manifest
