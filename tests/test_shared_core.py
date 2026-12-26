"""Compatibility imports and independently distributed shared-kernel artifacts."""
from importlib.util import module_from_spec, spec_from_file_location
import io
from pathlib import Path
import tarfile
import zipfile

import pytest

from fdisbull import memory_search as compatibility
from fdisbull_core import memory_search as shared


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("shared_distribution_guard", ROOT / "scripts/check_dist.py")
guard = module_from_spec(spec)
spec.loader.exec_module(guard)


def shared_wheel(path, *, extra=None, dependency=None, missing=None, version=None):
    version = version or guard.shared_source_version(ROOT)
    metadata = f"fdisbull_core-{version}.dist-info"
    files = {
        "fdisbull_core/__init__.py": f"__version__ = '{version}'\n".encode(),
        "fdisbull_core/memory_search.py": b"# authored package fixture\n",
        "fdisbull_core/pipe_rpc.py": b"# authored transport fixture\n",
        "fdisbull_core/agi_scene.py": b"# authored scene consumer fixture\n",
        "fdisbull_core/agi_view.py": b"# authored VIEW cel decoder fixture\n",
        metadata + "/METADATA": (
            "Metadata-Version: 2.1\nName: fdisbull-core\nVersion: " + version + "\n"
            "Requires-Python: >=3.12\n" + (f"Requires-Dist: {dependency}\n" if dependency else "")
        ).encode(),
        metadata + "/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        metadata + "/RECORD": b"",
    }
    if extra:
        files[extra] = b"unexpected"
    if missing:
        files.pop(missing)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def shared_wheel_path(tmp_path, version=None):
    version = version or guard.shared_source_version(ROOT)
    return tmp_path / f"fdisbull_core-{version}-py3-none-any.whl"


def write_tar(path, files):
    with tarfile.open(path, 'w:gz') as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def shared_sdist_path(tmp_path, version=None):
    version = version or guard.shared_source_version(ROOT)
    return tmp_path / f'fdisbull_core-{version}.tar.gz'


def shared_sdist(path, *, version=None, root=None, extra=None, missing=None,
                 pyproject_version=None, package_version=None,
                 pkg_info_version=None, egg_info_version=None):
    version = version or guard.shared_source_version(ROOT)
    root = root or f'fdisbull_core-{version}'
    files = {
        'pyproject.toml': f'''[project]
name = "fdisbull-core"
version = "{pyproject_version or version}"
'''.encode(),
        'MANIFEST.in': b'',
        'README.md': b'',
        'PROVENANCE.json': b'{}',
        'PKG-INFO': f'''Metadata-Version: 2.1
Name: fdisbull-core
Version: {pkg_info_version or version}
'''.encode(),
        'src/fdisbull_core.egg-info/PKG-INFO': f'''Metadata-Version: 2.1
Name: fdisbull-core
Version: {egg_info_version or version}
'''.encode(),
    }
    for name in guard.SHARED_MODULES:
        files['src/fdisbull_core/' + name] = (
            (f"__version__ = '{package_version or version}'\n").encode()
            if name == '__init__.py' else b''
        )
    if extra:
        files[extra] = b''
    if missing:
        files.pop(missing)
    write_tar(path, {root + '/' + name: data for name, data in files.items()})
    return path


def test_legacy_public_imports_resolve_to_one_shared_implementation():
    names = {"MAX_CANDIDATES", "MAX_INTERVALS", "MAX_RESULT_ROWS", "MAX_SNAPSHOT_BYTES",
             "plan_edit", "refine_search", "search_results", "snapshot_metadata",
             "start_search", "validate_search", "validate_snapshot"}
    assert set(compatibility.__all__) == names
    for name in names:
        assert getattr(compatibility, name) is getattr(shared, name)


def test_separate_shared_wheel_is_accepted(tmp_path):
    path = shared_wheel(shared_wheel_path(tmp_path))
    assert guard.check_archive(path) == 8


@pytest.mark.parametrize("extra", ["fdisbull/__init__.py", "dotbox/__init__.py",
                                    "fdisbull_core/unexpected.py"])
def test_shared_wheel_rejects_product_code_and_unlisted_modules(tmp_path, extra):
    path = shared_wheel(shared_wheel_path(tmp_path), extra=extra)
    with pytest.raises(ValueError):
        guard.check_archive(path)


@pytest.mark.parametrize("required", ["memory_search.py", "pipe_rpc.py", "agi_scene.py", "agi_view.py"])
def test_shared_wheel_requires_kernel_and_no_runtime_dependencies(tmp_path, required):
    path = shared_wheel_path(tmp_path)
    shared_wheel(path, missing="fdisbull_core/" + required)
    with pytest.raises(ValueError, match="missing|modules"):
        guard.check_archive(path)
    shared_wheel(path, dependency="fdisbull==0.34.1")
    with pytest.raises(ValueError, match="dependenc"):
        guard.check_archive(path)


def test_shared_wheel_rejects_coherent_stale_version(tmp_path):
    current = guard.shared_source_version(ROOT)
    stale = "0.1.0.dev6" if current != "0.1.0.dev6" else "0.0.0"
    path = shared_wheel(shared_wheel_path(tmp_path, stale), version=stale)
    with pytest.raises(ValueError, match="source tree|version"):
        guard.check_archive(path)


@pytest.mark.parametrize("field", ["filename", "metadata", "package", "duplicate", "dist-info"])
def test_shared_wheel_rejects_individual_identity_changes(tmp_path, field):
    version = guard.shared_source_version(ROOT)
    path = shared_wheel(shared_wheel_path(tmp_path))
    if field == "filename":
        path = path.rename(tmp_path / "fdisbull_core-other-py3-none-any.whl")
    else:
        with zipfile.ZipFile(path) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        with zipfile.ZipFile(path, "w") as archive:
            for name, payload in entries.items():
                if field == "dist-info" and ".dist-info/" in name:
                    name = name.replace(version, "other")
                if field == "package" and name.endswith("__init__.py"):
                    payload = b'__version__ = "other"\n'
                if name.endswith("/METADATA"):
                    if field == "metadata":
                        payload = payload.replace(version.encode(), b"other")
                    if field == "duplicate":
                        payload += b"Version: other\n"
                archive.writestr(name, payload)
    with pytest.raises(ValueError):
        guard.check_archive(path)


@pytest.mark.parametrize("declaration", ["root", "dotbox", "core", "package"])
def test_shared_version_requires_consistent_source(tmp_path, declaration):
    relative = {
        "root": "pyproject.toml",
        "dotbox": "apps/dotbox/pyproject.toml",
        "core": "packages/fdisbull-core/pyproject.toml",
        "package": "packages/fdisbull-core/src/fdisbull_core/__init__.py",
    }
    version = guard.shared_source_version(ROOT)
    for key, suffix in relative.items():
        path = tmp_path / suffix
        path.parent.mkdir(parents=True, exist_ok=True)
        selected = version if key != declaration else "0.0.0"
        if key == "package":
            path.write_text(f'__version__ = "{selected}"\n')
        elif key == "core":
            path.write_text(f'[project]\nname = "fdisbull-core"\nversion = "{selected}"\n')
        else:
            path.write_text(f'[project]\ndependencies = ["fdisbull-core=={selected}"]\n')
    with pytest.raises(ValueError):
        guard.shared_source_version(tmp_path)


def test_product_wheel_requires_one_exact_shared_core_pin():
    version = guard.shared_source_version(ROOT)
    pin = f'fdisbull-core=={version}'

    guard._require_shared_core_pin([pin], version, 'wheel')
    guard._require_shared_core_pin(['other>=1', f'FDISBULL_core == {version}'], version, 'wheel')
    for dependencies in ([], [pin, pin], [pin, f'fdisbull.core=={version}'],
                         [f'fdisbull-core>={version}'], [f'fdisbull-core[extra]=={version}'],
                         [pin + '; os_name == "posix"'], ['fdisbull-core==0.0.0']):
        with pytest.raises(ValueError, match='fdisbull-core'):
            guard._require_shared_core_pin(dependencies, version, 'wheel')


def test_shared_sdist_metadata_layout_is_accepted(tmp_path):
    path = shared_sdist(shared_sdist_path(tmp_path))
    assert guard.check_archive(path) > 0


@pytest.mark.parametrize("field", ["filename", "root", "pyproject", "package", "pkg-info", "egg-info"])
def test_shared_sdist_identity_must_match_source(tmp_path, field):
    version = guard.shared_source_version(ROOT)
    path = shared_sdist_path(tmp_path)
    if field == 'filename':
        shared_sdist(path)
        path = path.rename(tmp_path / 'fdisbull_core-other.tar.gz')
    elif field == 'root':
        shared_sdist(path, root='fdisbull_core-other')
    elif field == 'pyproject':
        shared_sdist(path, pyproject_version='other')
    elif field == 'package':
        shared_sdist(path, package_version='other')
    elif field == 'pkg-info':
        shared_sdist(path, pkg_info_version='other')
    else:
        shared_sdist(path, egg_info_version='other')
    with pytest.raises(ValueError):
        guard.check_archive(path)


@pytest.mark.parametrize("missing", ["PKG-INFO", "src/fdisbull_core.egg-info/PKG-INFO"])
def test_shared_sdist_requires_both_metadata_copies(tmp_path, missing):
    path = shared_sdist(shared_sdist_path(tmp_path), missing=missing)
    with pytest.raises(ValueError, match='metadata'):
        guard.check_archive(path)


@pytest.mark.parametrize("extra", [
    "apps/dotbox/__init__.py",
    "fdisbull/__init__.py",
    "src/dotbox/__init__.py",
    "src/fdisbull/__init__.py",
    "src/fdisbull_core/_native.pyd",
])
def test_shared_sdist_rejects_product_and_native_entries(tmp_path, extra):
    path = shared_sdist(shared_sdist_path(tmp_path), extra=extra)
    with pytest.raises(ValueError, match='Shared source archive'):
        guard.check_archive(path)


def test_product_sdist_rejects_dotbox_application(tmp_path):
    path = tmp_path / 'fdisbull-0.34.1.tar.gz'
    write_tar(path, {'fdisbull-0.34.1/apps/dotbox/__init__.py': b''})
    with pytest.raises(ValueError, match='DotBox'):
        guard.check_archive(path)
