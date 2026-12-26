#!/usr/bin/env python3
"""Compare distribution payloads with Git-tracked runtime and test support files.

Run from the authoritative checkout against all five freshly built artifacts.
This is a completeness and byte-identity check, not a privacy or runtime test;
run check_dist.py and isolated entry-point checks separately.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("package_contract", ROOT / "scripts/ci/package_contract.py")
package_contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(package_contract)
# The whole directories are the contract. New tracked resources must be shipped,
# regardless of extension; do not silently exclude unfamiliar files here.
CORE = "src/fdisbull/"
PLAYER = "player/fdisbull_player/"
SHARED = "packages/fdisbull-core/src/fdisbull_core/"
# Compare the tracked build declarations as exact paths in both source formats.
PROJECT_DECLARATIONS = ("pyproject.toml", "player/pyproject.toml")
SOURCE_SUPPORT = (
    "native/qemu-agi/",
    "native/qemu-clock/",
    "native/qemu-media/",
    "native/qemu-input/",
    "native/qemu-retrace/",
    "native/qemu-input-retrace/",
    "native/qemu-keyboard-press/",
    "native/qemu-keyboard-type/",
    "native/qemu-mouse-click/",
    "native/qemu-display-probe/",
    "native/qemu-vga-configuration/",
    "native/qemu-display-motion/",
    "native/qemu-dos-checkpoint/",
    "native/qemu-frame-history/",
    "native/qemu-frame-keys/",
    "native/qemu-instrumented-checkpoint/",
    "native/qemu-layers/",
    "native/qemu-task-private/",
    "native/qemu-task-context/",
    "native/qemu-task-scheduler/",
    "native/qemu-task-preemption/",
    "native/qemu-task-cascade/",
    "native/qemu-dos-provenance/",
    "native/qemu-dos-save-operations/",
    "native/qemu-dos-save-stop/",
    "native/qemu-chip8/",
    "native/qemu-chip8-devices/",
    "native/qemu-chip8-classic/",
    "native/qemu-chip8-layers/",
    "native/qemu-chip8-frames/",
    "native/qemu-chip8-frame-keys/",
    "packages/fdisbull-core/",
    "tests/",
    "scripts/",
    ".github/workflows/",
    ".github/retained-workflows/",
    ".gitlab-ci.yml",
    "skills/dos-target-media-rip/",
    "docs/evidence/gog-galaxy-chimprec-2026-11-02/receipt.json",
    "docs/evidence/scummvm-2026-11-01/verification.json",
    "docs/evidence/scummvm-2026-11-01/comparison.json",
    "docs/evidence/scummvm-gob-2026-11-01/verification.json",
    "docs/evidence/scummvm-gob-2026-11-01/comparison.json",
    "docs/evidence/0.32.0-release/README.md",
    "docs/evidence/0.32.0-release/intake.json",
    "docs/evidence/0.33.0-release/README.md",
    "docs/evidence/0.33.0-release/intake.json",
)


def tracked_payload(root: Path) -> dict[str, bytes]:
    result = subprocess.run(
        [
            "git", "-C", str(root), "ls-files", "-z", "--",
            CORE, PLAYER, *SOURCE_SUPPORT, *PROJECT_DECLARATIONS,
        ],
        check=True, stdout=subprocess.PIPE,
    )
    files = {}
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        name = raw.decode("utf-8")
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Tracked payload is not a regular file: {name}")
        files[name] = path.read_bytes()
    if any(not any(n.startswith(prefix) for n in files) for prefix in (CORE, PLAYER, SHARED)):
        raise ValueError("Source inventory lacks tracked core, shared, or player package")
    return files


def archive_payload(path: Path) -> dict[str, bytes]:
    result = {}
    def add(name: str, data: bytes) -> None:
        p = PurePosixPath(name)
        if p.is_absolute() or ".." in p.parts or str(p) != name or name in result:
            raise ValueError(f"Unsafe or duplicate archive member: {name}")
        result[name] = data
    if path.name.endswith((".zip", ".whl")):
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if item.is_dir():
                    continue
                # Unix symlinks must not be accepted as ordinary payloads.
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError(f"Archive contains a symlink: {item.filename}")
                add(item.filename, archive.read(item))
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            for item in archive:
                if item.isdir():
                    continue
                if not item.isfile():
                    raise ValueError(f"Archive contains a non-regular file: {item.name}")
                stream = archive.extractfile(item)
                if stream is None:
                    raise ValueError(f"Cannot read archive member: {item.name}")
                add(item.name, stream.read())
    else:
        raise ValueError(f"Unsupported archive: {path}")
    return result


def check_payload(source: dict[str, bytes], archive: dict[str, bytes], kind: str) -> None:
    if kind in {"sdist", "tool"}:
        roots = {name.split("/", 1)[0] for name in archive}
        if len(roots) != 1 or not next(iter(roots), "").startswith("fdisbull-"):
            raise ValueError(f"{kind}: unexpected source archive roots: {sorted(roots)}")
        prefix = next(iter(roots)) + "/"
        expected = {prefix + n: b for n, b in source.items()}
        # Detect unexpected package files too, without rejecting metadata or docs.
        # Declarations are exact members; pyproject.toml.bak is not a declaration.
        declarations = {prefix + n for n in PROJECT_DECLARATIONS}
        actual_names = {n for n in archive if any(n.startswith(prefix + p) for p in (CORE, PLAYER, *SOURCE_SUPPORT))}
        actual_names.update(declarations.intersection(archive))
    elif kind in {"core", "player", "shared"}:
        source_prefix, package_prefix = {"core": (CORE, "fdisbull/"),
                                         "player": (PLAYER, "fdisbull_player/"),
                                         "shared": (SHARED, "fdisbull_core/")}[kind]
        expected = {package_prefix + n[len(source_prefix):]: b for n, b in source.items() if n.startswith(source_prefix)}
        actual_names = {n for n in archive if n.startswith(package_prefix)}
    else:
        raise ValueError(f"Unknown artifact kind: {kind}")
    missing = sorted(set(expected) - set(archive))
    unexpected = sorted(actual_names - set(expected))
    changed = sorted(n for n, b in expected.items() if n in archive and hashlib.sha256(b).digest() != hashlib.sha256(archive[n]).digest())
    if missing or unexpected or changed:
        raise ValueError(f"{kind} payload mismatch: missing={missing}; unexpected={unexpected}; changed={changed}")


def _project_version(path: Path) -> str:
    with path.open("rb") as stream:
        project = tomllib.load(stream).get("project")
    version = project.get("version") if isinstance(project, dict) else None
    if not isinstance(version, str) or not version:
        raise ValueError(f"Missing project version: {path}")
    return version


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    for kind in ("core", "player", "shared", "sdist", "tool"):
        parser.add_argument("--" + kind, type=Path, required=True)
    parser.add_argument("--output", type=Path, help="Write a JSON receipt only after all comparisons pass")
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Receipt output already exists; choose a new path")
    source = tracked_payload(args.source_root)
    for kind in ("core", "player", "shared", "sdist", "tool"):
        path = getattr(args, kind)
        check_payload(source, archive_payload(path), kind)
    version = _project_version(args.source_root / "pyproject.toml")
    shared_version = _project_version(args.source_root / "packages/fdisbull-core/pyproject.toml")
    expected_names = package_contract.names(version=version, shared_version=shared_version)
    artifacts = {}
    for kind in package_contract.ROLES:
        path = getattr(args, kind)
        if path.name != expected_names[kind]:
            raise ValueError(f"Unexpected {kind} artifact name: {path.name}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        artifacts[kind] = {"name": path.name, "sha256": digest.hexdigest(), "size_bytes": path.stat().st_size}
    package_contract.verify_wheels(
        artifacts, {kind: getattr(args, kind) for kind in package_contract.WHEELS})
    for kind in package_contract.ROLES:
        print(f"OK {kind}: {getattr(args, kind)}")
    if args.output:
        commit = subprocess.check_output(["git", "-C", str(args.source_root), "rev-parse", "HEAD"], text=True).strip()
        dirty = bool(subprocess.check_output(["git", "-C", str(args.source_root), "status", "--porcelain", "--untracked-files=no"], text=True).strip())
        receipt = {"schema": package_contract.SCHEMA, "source_commit": commit, "tracked_worktree_dirty": dirty,
                   "version": version, "shared_version": shared_version,
                   "inventory_counts": {"core": sum(n.startswith(CORE) for n in source),
                                        "player": sum(n.startswith(PLAYER) for n in source),
                                        "shared": sum(n.startswith(SHARED) for n in source),
                                        "source_total": len(source)}, "artifacts": artifacts}
        package_contract.validate(receipt, commit, allow_dirty=True)
        with args.output.open("x") as stream:
            stream.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
