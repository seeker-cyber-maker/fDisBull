"""Discovery must work before native dependencies, targets or live tests."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from fdisbull.cli import main, respond


def catalog(report):
    return {item["id"]: item for item in report["capabilities"]}


def test_cli_and_projectless_json_agree(capsys):
    assert main(['capabilities']) == 0
    wire = capsys.readouterr().out
    cli = json.loads(wire)
    reply = respond({'method': 'capabilities'}, default_project='/does/not/exist.fdb')
    assert cli['ok'] and reply['ok']
    assert cli['result'] == reply['result']
    assert cli['result']['format'] == 'fdisbull-capabilities-1'
    # Measure the actual compact wire reply, including its newline, rather
    # than reserializing it with extra whitespace. Keep 16 KiB of the hard 64 KiB envelope free for growth.
    # Recovered entries outgrew the historical half-envelope budget.
    assert len(wire.encode()) < 48 * 1024
    assert all(item['status'] == 'read' for item in cli['result']['sources'].values())


def test_discovery_needs_no_site_packages_or_native_imports():
    root = Path(__file__).resolve().parents[1]
    code = """
import json, sys
from fdisbull.cli import invoke
report = invoke('capabilities', {})
assert not ({'fdisbull.project', 'fdisbull.ghidra_arm64', 'fdisbull.macos_lldb',
             'fdisbull.uil_native', 'fdisbull.uil_native_codegen', 'fdisbull.uil_desktop',
             'lief', 'capstone', 'iced_x86', 'PIL'} & set(sys.modules))
print(json.dumps(report))
"""
    result = subprocess.run(
        [sys.executable, "-S", "-c", code],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["dependencies"]["capstone"]["status"] == "not_found"
    assert catalog(report)["decode.arm64"]["availability"] == "missing_dependencies"


def test_discovery_never_starts_a_tool_or_target(monkeypatch):
    import fdisbull.capabilities as module

    def forbidden(*args, **kwargs):
        raise AssertionError("discovery launched a process")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    report = module.capabilities()
    assert report["discovery"] == {
        "external_tools_executed": False,
        "targets_executed": False,
        "native_modules_imported": False,
        "runtime_validation": "not_run",
    }
    assert all(
        item["runtime_validation"] == "not_run" for item in report["capabilities"]
    )


def test_chip8_profile_discovery_preserves_native_and_pipeline_limits():
    from fdisbull.capabilities import capabilities
    items = catalog(capabilities())
    assert items['decode.chip8']['architectures'] == ['chip8-classic-16be']
    assert items['debug.chip8']['availability'] == 'not_checked'
    assert items['debug.chip8']['runtime_validation'] == 'not_run'
    assert items['debug.chip8']['maturity'] == 'experimental'
    scope = items['debug.chip8']['scope']
    assert 'CHIP-8 v6: layers/hooks, owned keys, lossless histories' in scope
    assert 'Full recovery without key reinjection' in scope
    assert 'frozen V0..VF/I/PC/RAM undo' in scope
    assert 'paired trials' in scope
    assert 'checkpoint tool required' in scope
    assert 'No partial resume, VBlank or parity claim' in scope


def test_detected_executable_is_not_runtime_validation(tmp_path, monkeypatch):
    import fdisbull.capabilities as module

    monkeypatch.setattr(module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(module.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(
        module,
        "_python_dependency",
        lambda name, distribution: {
            "kind": "python",
            "status": "detected",
            "version": None,
            "validation": "not_imported",
        },
    )
    fake = tmp_path / "tool"
    fake.write_text("#!/bin/sh\nexit 99\n")
    fake.chmod(0o700)
    report = module.capabilities(
        analyze_headless=str(fake), lldb=str(fake), java=str(fake)
    )
    items = catalog(report)
    assert report["dependencies"]["ghidra-headless"]["status"] == "detected"
    assert items["decompile.macho-arm64"]["availability"] == "dependencies_detected"
    assert items["debug.macos-arm64"]["availability"] == "dependencies_detected"
    assert items["decompile.macho-arm64"]["runtime_validation"] == "not_run"
    assert items["debug.macos-arm64"]["runtime_validation"] == "not_run"


def test_explicit_paths_do_not_fall_back_to_path(tmp_path, monkeypatch):
    import fdisbull.capabilities as module

    monkeypatch.setattr(module.shutil, "which", lambda name: sys.executable)
    directory = tmp_path / "directory"
    directory.mkdir()
    not_executable = tmp_path / "file"
    not_executable.write_text("plain file")
    not_executable.chmod(0o600)
    report = module.capabilities(
        analyze_headless=str(tmp_path / "absent"),
        lldb=str(directory),
        java=str(not_executable),
    )
    assert all(
        report["dependencies"][name]["status"] == "not_found"
        for name in ("ghidra-headless", "lldb", "java")
    )


def test_path_expansion_failure_stays_in_protocol(monkeypatch):
    import fdisbull.capabilities as module

    def unknown_user(self):
        raise RuntimeError("cannot determine home directory")

    monkeypatch.setattr(module.Path, "expanduser", unknown_user)
    reply = respond({"method": "capabilities", "params": {"lldb": "~unknown/tool"}})
    assert not reply["ok"] and reply["error"]["type"] == "ValueError"


def test_wrong_host_and_unsupported_semantics_are_explicit(monkeypatch):
    import fdisbull.capabilities as module

    monkeypatch.setattr(module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(module.platform, "machine", lambda: "x86_64")
    items = catalog(module.capabilities())
    assert items["debug.macos-arm64"]["availability"] == "host_unsupported"
    for name in (
        "uil.native-app-export",
        "uil.macos-host-effects",
        "compile.macos-arm64",
    ):
        assert items[name]["implementation"] == "unsupported"
        assert items[name]["availability"] == "unsupported"
    assert "input reader" in items["lift.c-u16"]["scope"]
    assert "statement view" in items["view.c-x86-16"]["scope"]
    assert "4 KiB" in items["decompile.macho-arm64"]["scope"]
    assert items["view.c-x86-16"]["independent_decompiler"] is False
    assert items["decompile.macho-arm64"]["maturity"] == "experimental"


@pytest.mark.parametrize(
    "params",
    [
        {"unknown": True},
        {"project": "x"},
        {"lldb": []},
        {"java": True},
        {"analyze_headless": ""},
    ],
)
def test_bad_parameters_are_refused(params):
    assert not respond({"method": "capabilities", "params": params})["ok"]


def test_provider_identity_changes_when_source_changes(tmp_path, monkeypatch):
    import fdisbull.capabilities as module

    monkeypatch.setattr(module, "_PACKAGE_ROOT", tmp_path)
    (tmp_path / "decoder.py").write_text("first")
    first = module.capabilities()
    (tmp_path / "decoder.py").write_text("second")
    second = module.capabilities()
    assert (
        first["package"]["provider_fingerprint"]
        != second["package"]["provider_fingerprint"]
    )
    assert first["package"]["source_revision"] is None
    assert second["package"]["release_status"] == "not_determined"
    assert (
        first["sources"]["decoder.py"]["sha256"]
        != second["sources"]["decoder.py"]["sha256"]
    )
    assert (
        catalog(first)["decompile.macho-arm64"]["availability"] == "component_missing"
    )


def test_common_native_and_desktop_are_bounded_unqualified_discovery_entries():
    from fdisbull.capabilities import capabilities

    report = capabilities()
    items = catalog(report)
    assert set(items["compile.common-native"]["interfaces"]) == {
        "cli:uil-compile",
        "cli:uil-link",
        "cli:uil-components",
        "cli:uil-build",
        "cli:uil-seal",
    }
    assert set(items["uil.common-desktop"]["interfaces"]) == {
        "cli:uil-desktop",
        "cli:uil-desktop-build",
        "cli:uil-desktop-seal",
    }
    for name in ("compile.common-native", "uil.common-desktop"):
        item = items[name]
        assert item["implementation"] == "partial" and item["maturity"] == "bounded"
        assert item["targets"] == ["macos-arm64", "linux-x64", "windows-x64"]
        assert item["availability"] in ("not_checked", "missing_dependencies")
        assert item["runtime_validation"] == "not_run"
        assert all(
            report["sources"][path]["status"] == "read" for path in item["providers"]
        )
    assert report["dependencies"]["native-c-compiler"] == {
        "kind": "configuration",
        "status": "not_selected",
    }
    assert report["dependencies"]["native-window-services"] == {
        "kind": "configuration",
        "status": "not_selected",
    }
    assert items["compile.macos-arm64"]["implementation"] == "unsupported"
    assert items["compile.macos-arm64"]["bounded_alternatives"] == [
        "compile.common-native",
        "uil.common-desktop",
    ]


def test_desktop_template_changes_and_missing_files_affect_discovery(
    tmp_path, monkeypatch
):
    import fdisbull.capabilities as module

    original = module._PACKAGE_ROOT
    providers = catalog(module.capabilities())["uil.common-desktop"]["providers"]
    for name in providers:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((original / name).read_bytes())
    monkeypatch.setattr(module, "_PACKAGE_ROOT", tmp_path)
    first = module.capabilities()
    path = tmp_path / "native_runtime/memory-appkit.m"
    path.write_bytes(path.read_bytes() + b"\n/* Authored identity probe. */\n")
    changed = module.capabilities()
    assert (
        first["package"]["provider_fingerprint"]
        != changed["package"]["provider_fingerprint"]
    )
    assert (
        first["sources"]["native_runtime/memory-appkit.m"]["sha256"]
        != changed["sources"]["native_runtime/memory-appkit.m"]["sha256"]
    )
    path.unlink()
    missing = module.capabilities()
    assert catalog(missing)["uil.common-desktop"]["availability"] == "component_missing"


def test_mutating_returned_common_catalog_does_not_expand_fixed_file_reads():
    from fdisbull.capabilities import capabilities

    first = capabilities()
    catalog(first)["uil.common-desktop"]["providers"].append("../unadmitted-input")
    second = capabilities()
    assert "../unadmitted-input" not in second["sources"]
    assert (
        "../unadmitted-input" not in catalog(second)["uil.common-desktop"]["providers"]
    )


def test_structure_discovery_requires_the_shared_wad_directory_reader(tmp_path, monkeypatch):
    from fdisbull import capabilities as module

    key = 'analysis.structure-discovery'
    providers = catalog(module.capabilities())[key]['providers']
    assert 'wad_archive.py' in providers
    for name in providers:
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes((module._PACKAGE_ROOT / name).read_bytes())
    monkeypatch.setattr(module, '_PACKAGE_ROOT', tmp_path)
    assert catalog(module.capabilities())[key]['availability'] != 'component_missing'
    (tmp_path / 'wad_archive.py').unlink()
    assert catalog(module.capabilities())[key]['availability'] == 'component_missing'


def test_rust_dos_discovery_is_read_only(tmp_path, capsys, monkeypatch):
    program = tmp_path / "rust-dos"
    monkeypatch.setattr("shutil.which", lambda name: sys.executable)
    assert main(["capabilities", "--rust-dos", str(program)]) == 0
    report = json.loads(capsys.readouterr().out)["result"]
    assert report["dependencies"]["rust-dos"]["status"] == "not_found"
    assert catalog(report)["debug.rust-dos"]["availability"] == "missing_dependencies"
    program.write_text("#!/bin/sh\nexit 1\n")
    program.chmod(0o700)
    reply = respond({"method": "capabilities", "params": {"rust_dos": str(program)}})
    result = reply["result"]
    assert result["dependencies"]["rust-dos"] == {
        "kind": "executable", "status": "detected", "selection": "explicit",
        "path": str(program), "version": None, "validation": "not_executed"}
    item = catalog(result)["debug.rust-dos"]
    assert item["runtime_validation"] == "not_run" and item["maturity"] == "experimental"
    assert "cli:debug --backend rust-dos" in item["interfaces"]
    assert {"json:debug-run", "json:debug-breakpoint"} <= set(item["interfaces"])
    package = Path(__file__).resolve().parents[1] / "src/fdisbull"
    # Both DOS debuggers read paused VGA bytes through the shared module.
    shared = "dos_mode13.py"
    assert set(item["providers"]) == {p.name for p in package.glob("rust_dos*.py")} | {shared}
    reference = catalog(result)["debug.dos"]
    assert shared in reference["providers"]
    for debugger in (item, reference):
        assert "json:debug-frame-probe" in debugger["interfaces"]
    assert all(result["sources"][name]["status"] == "read" for name in item["providers"])
