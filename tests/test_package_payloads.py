"""The release gate must detect omissions without a hand-maintained file list."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import subprocess
import zipfile

import pytest

spec = spec_from_file_location("check_package_payloads", Path(__file__).parents[1] / "scripts/check_package_payloads.py")
gate = module_from_spec(spec)
spec.loader.exec_module(gate)


def test_tracks_new_resource_and_checks_all_five_artifacts(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    source = {
        "src/fdisbull/__init__.py": b"core",
        "src/fdisbull/data/new-resource.swift": b"helper",
        "player/fdisbull_player/__init__.py": b"player",
        "packages/fdisbull-core/src/fdisbull_core/__init__.py": b"shared",
        "packages/fdisbull-core/src/fdisbull_core/memory_search.py": b"kernel",
        "tests/new-support.mjs": b"test",
        "scripts/new-support.c": b"support",
        "native/qemu-input-retrace/private-api.patch": b"retrace input extension",
        "native/qemu-display-probe/private-api.patch": b"sparse retained renderer extension",
        "native/qemu-vga-configuration/private-api.patch": b"VGA configuration identity extension",
        "native/qemu-display-motion/private-api.patch": b"publication-bound relative motion extension",
        "native/qemu-dos-checkpoint/README.md": b"checkpoint source notes",
        "native/qemu-dos-checkpoint/source-manifest.json": b"{}",
        "native/qemu-dos-checkpoint/checkpoint.patch": b"checkpoint patch",
        "native/qemu-frame-history/README.md": b"frame history notes",
        "native/qemu-frame-history/source-manifest.json": b"{}",
        "native/qemu-frame-history/frame-history.patch": b"frame history patch",
        "native/qemu-frame-keys/README.md": b"frame keys notes",
        "native/qemu-frame-keys/source-manifest.json": b"{}",
        "native/qemu-frame-keys/frame-keys.patch": b"frame keys patch",
        "native/qemu-instrumented-checkpoint/README.md": b"instrumented checkpoint notes",
        "native/qemu-instrumented-checkpoint/source-manifest.json": b"{}",
        "native/qemu-instrumented-checkpoint/checkpoint.patch": b"instrumented checkpoint patch",
        "native/qemu-layers/README.md": b"layers notes",
        "native/qemu-layers/source-manifest.json": b"{}",
        "native/qemu-layers/layers.patch": b"layers patch",
        "native/qemu-task-private/README.md": b"task private notes",
        "native/qemu-task-private/source-manifest.json": b"{}",
        "native/qemu-task-private/task-private.patch": b"task private patch",
        "native/qemu-task-context/README.md": b"task context notes",
        "native/qemu-task-context/source-manifest.json": b"{}",
        "native/qemu-task-context/task-context.patch": b"task context patch",
        "native/qemu-task-scheduler/README.md": b"scheduler notes",
        "native/qemu-task-scheduler/source-manifest.json": b"{}",
        "native/qemu-task-scheduler/scheduler.patch": b"scheduler patch",
        "native/qemu-task-preemption/README.md": b"preemption notes",
        "native/qemu-task-preemption/source-manifest.json": b"{}",
        "native/qemu-task-preemption/preemption.patch": b"preemption patch",
        "native/qemu-task-cascade/README.md": b"cascade notes",
        "native/qemu-task-cascade/source-manifest.json": b"{}",
        "native/qemu-task-cascade/cascade.patch": b"cascade patch",
        "native/qemu-dos-provenance/README.md": b"save provenance notes",
        "native/qemu-dos-provenance/source-manifest.json": b"{}",
        "native/qemu-dos-provenance/provenance.patch": b"save provenance patch",
        "native/qemu-dos-save-operations/README.md": b"overwrite/seek/rename source notes",
        "native/qemu-dos-save-operations/source-manifest.json": b"{}",
        "native/qemu-dos-save-operations/operations.patch": b"save operations patch",
        "native/qemu-dos-save-stop/README.md": b"automatic safe stop notes",
        "native/qemu-dos-save-stop/source-manifest.json": b"{}",
        "native/qemu-dos-save-stop/stop.patch": b"safe stop patch",
        "native/qemu-chip8/README.md": b"CHIP-8 target notes",
        "native/qemu-chip8/source-manifest.json": b"{}",
        "native/qemu-chip8/chip8.patch": b"CHIP-8 TCG CPU and machine patch",
        "native/qemu-chip8-devices/README.md": b"CHIP-8 devices notes",
        "native/qemu-chip8-devices/source-manifest.json": b"{}",
        "native/qemu-chip8-devices/devices.patch": b"CHIP-8 display keypad and timers patch",
        "native/qemu-chip8-classic/README.md": b"CHIP-8 classic notes",
        "native/qemu-chip8-classic/source-manifest.json": b"{}",
        "native/qemu-chip8-classic/classic.patch": b"CHIP-8 classic and checkpointed RNG patch",
        "native/qemu-chip8-layers/README.md": b"CHIP-8 layer notes",
        "native/qemu-chip8-layers/source-manifest.json": b"{}",
        "native/qemu-chip8-layers/layers.patch": b"CHIP-8 native layers patch",
        "native/qemu-chip8-frames/README.md": b"CHIP-8 frame sample notes",
        "native/qemu-chip8-frames/source-manifest.json": b"{}",
        "native/qemu-chip8-frames/frames.patch": b"CHIP-8 native frame sample patch",
        "native/qemu-chip8-frame-keys/README.md": b"CHIP-8 frame key notes",
        "native/qemu-chip8-frame-keys/source-manifest.json": b"{}",
        "native/qemu-chip8-frame-keys/keys.patch": b"CHIP-8 native frame keys patch",
    }
    for name, data in source.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    assert gate.tracked_payload(tmp_path) == source
    artifacts = {
        "core": {"fdisbull/" + n[len(gate.CORE):]: b for n, b in source.items() if n.startswith(gate.CORE)},
        "player": {"fdisbull_player/" + n[len(gate.PLAYER):]: b for n, b in source.items() if n.startswith(gate.PLAYER)},
        "shared": {"fdisbull_core/" + n[len(gate.SHARED):]: b for n, b in source.items() if n.startswith(gate.SHARED)},
        "sdist": {"fdisbull-1/" + n: b for n, b in source.items()},
        "tool": {"fdisbull-1/" + n: b for n, b in source.items()},
    }
    for kind, contents in artifacts.items():
        gate.check_payload(source, contents, kind)
        victim = next(n for n in contents if "new-resource.swift" in n) if kind not in ("player", "shared") else next(iter(contents))
        damaged = dict(contents)
        del damaged[victim]
        with pytest.raises(ValueError, match="missing="):
            gate.check_payload(source, damaged, kind)
        damaged = dict(contents)
        damaged[victim] = b"modified"
        with pytest.raises(ValueError, match="changed="):
            gate.check_payload(source, damaged, kind)


def test_rejects_duplicate_archive_entries(tmp_path):
    path = tmp_path / "test.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fdisbull/file", b"one")
        with pytest.warns(UserWarning, match="Duplicate"):
            archive.writestr("fdisbull/file", b"two")
    with pytest.raises(ValueError, match="duplicate"):
        gate.archive_payload(path)


def test_source_support_omission_and_unexpected_file_fail():
    source = {"src/fdisbull/__init__.py": b"core", "player/fdisbull_player/__init__.py": b"player",
              "tests/new-check.mjs": b"test"}
    contents = {"fdisbull-1/" + name: data for name, data in source.items()}
    del contents["fdisbull-1/tests/new-check.mjs"]
    with pytest.raises(ValueError, match="new-check.mjs"):
        gate.check_payload(source, contents, "tool")
    contents["fdisbull-1/tests/new-check.mjs"] = b"test"
    contents["fdisbull-1/src/fdisbull/untracked.py"] = b"unexpected"
    with pytest.raises(ValueError, match="unexpected=.*untracked.py"):
        gate.check_payload(source, contents, "tool")


def test_rejects_archive_symlinks(tmp_path):
    path = tmp_path / "links.zip"
    link = zipfile.ZipInfo("fdisbull/link")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(link, "target")
    with pytest.raises(ValueError, match="symlink"):
        gate.archive_payload(path)


@pytest.mark.parametrize("stale_pin", [False, True])
def test_receipt_binds_commit_and_artifact_bytes(tmp_path, stale_pin):
    import base64
    import hashlib
    import io
    import json
    import sys
    import tarfile
    contract = gate.package_contract
    names = contract.names()
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    files = {
        "pyproject.toml": (
            '[build-system]\n'
            'requires = ["setuptools>=68"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            '[project]\n'
            'name = "fdisbull"\n'
            f'dependencies = ["fdisbull-core=={contract.SHARED_VERSION}"]\n'
            f'version = "{contract.VERSION}"\n'
        ).encode(),
        "packages/fdisbull-core/pyproject.toml": (
            '[build-system]\n'
            'requires = ["setuptools>=68"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            '[project]\n'
            'name = "fdisbull-core"\n'
            f'version = "{contract.SHARED_VERSION}"\n'
        ).encode(),
        "player/pyproject.toml": (
            '[build-system]\n'
            'requires = ["setuptools>=68"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            '[project]\n'
            'name = "fdisbull-player"\n'
            f'version = "{contract.VERSION}"\n'
        ).encode(),
        "src/fdisbull/__init__.py": b"core",
        "player/fdisbull_player/__init__.py": b"player",
        "packages/fdisbull-core/src/fdisbull_core/__init__.py": b"shared",
    }
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"], check=True)

    def wheel(path, distribution, version, module, content):
        dist_info = f"{distribution}-{version}.dist-info"
        entries = {
            module: content,
            f"{dist_info}/METADATA": (
                'Metadata-Version: 2.1\n'
                f"Name: {distribution.replace('_', '-')}\n"
                f"Version: {version}\n"
                + (f"Requires-Dist: fdisbull-core=={'0.1.0.dev6' if stale_pin else contract.SHARED_VERSION}\n" if distribution == 'fdisbull' else '')
            ).encode(),
            f"{dist_info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        record = []
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                record.append(f"{name},sha256={digest},{len(data)}")
            record.append(f"{dist_info}/RECORD,,")
            archive.writestr(f"{dist_info}/RECORD", "\n".join(record) + "\n")
        return path

    artifacts = {
        "core": wheel(tmp_path / names["core"], "fdisbull", contract.VERSION, "fdisbull/__init__.py", b"core"),
        "shared": wheel(tmp_path / names["shared"], "fdisbull_core", contract.SHARED_VERSION, "fdisbull_core/__init__.py", b"shared"),
        "player": wheel(tmp_path / names["player"], "fdisbull_player", contract.VERSION, "fdisbull_player/__init__.py", b"player"),
    }
    sdist_metadata = f"Metadata-Version: 2.1\nName: fdisbull\nVersion: {contract.VERSION}\n".encode()
    sdist = tmp_path / names["sdist"]
    with tarfile.open(sdist, "w:gz") as archive:
        for name, content in {**files, "PKG-INFO": sdist_metadata}.items():
            info = tarfile.TarInfo(f"fdisbull-{contract.VERSION}/{name}")
            info.size = len(content)
            info.mode = 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(content))
    artifacts["sdist"] = sdist
    tool = tmp_path / names["tool"]
    with zipfile.ZipFile(tool, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(f"fdisbull-{contract.VERSION}/{name}", content)
    artifacts["tool"] = tool
    args = []
    for kind in contract.ROLES:
        args += ["--" + kind, str(artifacts[kind])]
    output = tmp_path / "receipt.json"
    command = [sys.executable, str(Path(gate.__file__)), "--source-root", str(repo), "--output", str(output), *args]
    if stale_pin:
        for invocation in (command, command[:4] + args):
            result = subprocess.run(invocation, capture_output=True)
            assert result.returncode != 0 and b'pin' in result.stderr
        assert not output.exists()
        return
    subprocess.run(command, check=True)
    receipt = json.loads(output.read_text())
    assert receipt["source_commit"] == subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    assert receipt["tracked_worktree_dirty"] is False
    assert receipt["inventory_counts"] == {"core": 1, "player": 1, "shared": 1, "source_total": len(files)}
    assert receipt["schema"] == "fdisbull-package-payloads-2"
    assert receipt["version"] == "0.35.0" and receipt["shared_version"] == "0.1.0.dev7"
    contract.validate(receipt, receipt["source_commit"])
    assert receipt["artifacts"]["core"]["sha256"] == hashlib.sha256((tmp_path / names["core"]).read_bytes()).hexdigest()
    (repo / "src/fdisbull/__init__.py").write_bytes(b"changed")
    output.unlink()
    result = subprocess.run([sys.executable, str(Path(gate.__file__)), "--source-root", str(repo), "--output", str(output), *args], capture_output=True)
    assert result.returncode != 0
    assert not output.exists()


def test_tool_release_selector_includes_patch_chain_and_excludes_binary(tmp_path):
    from importlib.util import module_from_spec, spec_from_file_location
    from setuptools._distutils.filelist import FileList

    path = Path(__file__).parents[1] / "scripts/build_release.py"
    spec = spec_from_file_location("build_release_payload_test", path)
    builder = module_from_spec(spec)
    spec.loader.exec_module(builder)

    for name in (*builder.ROOT_FILES, *builder.DOC_EXAMPLE_FILES):
        file_path = tmp_path / name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("fixture")

    directories = (
        "qemu-dos-checkpoint", "qemu-frame-history", "qemu-frame-keys",
        "qemu-frame-key-repeat", "qemu-dosbox-typematic", "qemu-instrumented-checkpoint",
        "qemu-video-mode13-phase",
        "qemu-layers", "qemu-task-private",
        "qemu-task-context", "qemu-task-scheduler", "qemu-task-preemption",
        "qemu-task-cascade", "qemu-dos-provenance", "qemu-dos-save-operations", "qemu-dos-save-stop", "qemu-chip8", "qemu-chip8-devices", "qemu-chip8-classic", "qemu-chip8-layers", "qemu-chip8-frames", "qemu-chip8-frame-keys",
    )
    manifest_rules = (Path(__file__).parents[1] / "MANIFEST.in").read_text().splitlines()
    expected = set()
    for directory in directories:
        root = tmp_path / "native" / directory
        root.mkdir(parents=True, exist_ok=True)
        for name in ("README.md", "source-manifest.json", "patch.patch"):
            target = root / name
            target.write_text("fixture")
            expected.add(target.relative_to(tmp_path))
        (root / "qemu-system-x86_64").write_bytes(b"runtime binary")

    selected = {p.relative_to(tmp_path) for p in builder.release_files(tmp_path)}
    assert expected <= selected
    assert not any(p.name == "qemu-system-x86_64" for p in selected)

    source_manifest = FileList()
    source_manifest.allfiles = [str(path.relative_to(tmp_path))
                                for path in tmp_path.rglob("*") if path.is_file()]
    for rule in manifest_rules:
        if rule.startswith(("recursive-include native ", "recursive-include native/", "global-exclude ")):
            source_manifest.process_template_line(rule)
    source_files = {Path(path) for path in source_manifest.files}
    assert expected <= source_files
    assert not any(path.name == "qemu-system-x86_64" for path in source_files)


def test_ci_control_assets_in_real_sdist_and_tool_payload(tmp_path):
    """Both source artifacts must carry exact tracked CI control assets."""
    import runpy
    import sys

    root = Path(__file__).resolve().parents[1]
    assets = (
        "scripts/ci/RECOVERY.md",
        "scripts/ci/fdisbull-ci-production.service",
        "scripts/ci/qualification-policy.json",
    )
    source = {name: (root / name).read_bytes() for name in assets}
    source.update({
        "src/fdisbull/__init__.py": b"core\n",
        "player/fdisbull_player/__init__.py": b"player\n",
    })
    fixture = tmp_path / "source"
    fixture.mkdir()
    (fixture / "MANIFEST.in").write_bytes((root / "MANIFEST.in").read_bytes())
    (fixture / "setup.py").write_text(
        'from setuptools import setup\nsetup(name="fdisbull", version="0.0.0", packages=[])\n'
    )
    (fixture / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools>=68"]\nbuild-backend = "setuptools.build_meta"\n'
    )
    for name, data in source.items():
        path = fixture / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    source["pyproject.toml"] = (fixture / "pyproject.toml").read_bytes()
    output = tmp_path / "dist"
    output.mkdir()
    subprocess.run(
        [sys.executable, "-c", "import setuptools.build_meta, sys; setuptools.build_meta.build_sdist(sys.argv[1])", str(output)],
        cwd=fixture, check=True, capture_output=True,
    )
    archives = list(output.glob("*.tar.gz"))
    assert len(archives) == 1
    sdist = gate.archive_payload(archives[0])
    build_release = runpy.run_path(str(root / "scripts/build_release.py"))
    tool_files = {p.relative_to(root).as_posix() for p in build_release["release_files"](root)}
    tool = {"fdisbull-0.0.0/" + name: data for name, data in source.items() if name in tool_files}
    for kind, archive in (("sdist", sdist), ("tool", tool)):
        gate.check_payload(source, archive, kind)
        for name in assets:
            member = "fdisbull-0.0.0/" + name
            missing = dict(archive)
            del missing[member]
            with pytest.raises(ValueError, match="missing=.*" + re.escape(name)):
                gate.check_payload(source, missing, kind)
            changed = dict(archive)
            changed[member] = b"altered"
            with pytest.raises(ValueError, match="changed=.*" + re.escape(name)):
                gate.check_payload(source, changed, kind)
