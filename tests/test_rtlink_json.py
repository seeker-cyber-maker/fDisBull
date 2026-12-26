"""Authored fixture coverage of the projectless JSON interface."""

import pytest


def test_projectless_rtlink_json_contracts(tmp_path):
    import hashlib
    import json

    from fdisbull.cli import respond
    from tests.test_rtlink import authored

    source = authored()
    path = tmp_path / 'authored.exe'
    path.write_bytes(source)
    unused = tmp_path / 'unused.fdb'

    def call(method, **params):
        response = respond({'method': method, 'params': {'path': str(path), **params}},
                           default_project=str(unused))
        assert response['ok'], response
        return response['result']

    report = call('rtlink-inspect')
    assert set(report) == {
        'format', 'profile', 'source_sha256', 'source_bytes', 'marker_file_offset',
        'mz', 'index_file_offset', 'overlay_count', 'overlays', 'total_relocations',
        'available_overlay_bytes', 'unavailable_terminal_bytes',
        'reused_load_segment_fields', 'residual_ranges', 'original_executed',
        'runtime_mapping_verified', 'flattened_executable_produced', 'limitations',
    }
    assert report['format'] == 'fdisbull-rtlink-1'
    assert report['profile'] == 'rtlink-plus-embedded-v2'
    assert report['source_sha256'] == hashlib.sha256(source).hexdigest()
    assert report['source_bytes'] == len(source)
    assert report['overlay_count'] == len(report['overlays']) >= 2
    assert report['total_relocations'] == sum(row['relocation_count'] for row in report['overlays'])
    assert report['available_overlay_bytes'] == sum(row['available_code_bytes'] for row in report['overlays'])
    assert report['unavailable_terminal_bytes'] == sum(row['unavailable_terminal_bytes'] for row in report['overlays'])
    assert report['original_executed'] is False
    assert report['runtime_mapping_verified'] is False
    assert report['flattened_executable_produced'] is False
    assert len(report['limitations']) == 4
    assert json.loads(json.dumps(report)) == report

    view = call('rtlink-disasm', overlay_id=2, max_instructions=2)
    assert set(view) == {
        'format', 'source_sha256', 'overlay_id', 'code_sha256', 'address_space',
        'instructions', 'decoded_bytes', 'selected_bytes', 'reachable',
        'runtime_mapping_verified', 'scope',
    }
    assert view['format'] == 'fdisbull-rtlink-disassembly-1'
    assert view['source_sha256'] == report['source_sha256']
    assert view['overlay_id'] == 2
    assert view['address_space'] == 'overlay-relative-unrelocated'
    assert view['reachable'] == 'unknown'
    assert view['runtime_mapping_verified'] is False
    assert len(view['instructions']) <= 2
    assert json.loads(json.dumps(view)) == view

    manifest = call('rtlink-extract', output=str(tmp_path / 'export'))
    assert set(manifest) == set(report) | {'files', 'private_game_derived_data'}
    assert manifest['source_sha256'] == report['source_sha256']
    assert manifest['private_game_derived_data'] is True
    assert manifest['files']
    assert all(set(item) == {'path', 'source_offset', 'bytes', 'sha256', 'relocations_applied'}
               and item['relocations_applied'] is False for item in manifest['files'])
    assert (tmp_path / 'export' / 'rtlink-manifest.json').is_file()
    assert not unused.exists()


def test_identity_private_regions_and_no_overwrite(tmp_path):
    import json
    from hashlib import sha256
    from fdisbull.cli import respond
    from tests.test_rtlink import authored

    raw = authored(shortfall=4)
    path = tmp_path / 'sample.exe'
    path.write_bytes(raw)
    dest = tmp_path / 'regions'
    params = {'path': str(path), 'output': str(dest), 'expected_sha256': '0'*64}
    request = {'id': 'regions', 'method': 'rtlink-extract', 'params': params}
    assert not respond(request)['ok'] and not dest.exists()
    params['expected_sha256'] = sha256(raw).hexdigest()
    reply = respond(request)
    assert reply['ok'] and reply['id'] == 'regions'
    manifest = reply['result']
    assert json.loads((dest / 'rtlink-manifest.json').read_text()) == manifest
    assert manifest['unavailable_terminal_bytes'] == 4
    assert [f['path'] for f in manifest['files']] == [
        'root-image.raw', 'overlay-0002.raw', 'overlay-0003.raw']
    for item in manifest['files']:
        off, size = item['source_offset'], item['bytes']
        saved = (dest / item['path']).read_bytes()
        assert saved == raw[off:off+size]
        assert sha256(saved).hexdigest() == item['sha256']
    assert not respond(request)['ok']
    assert path.read_bytes() == raw


def test_json_rejects_invalid_bounds_and_preserves_current_validation(tmp_path):
    from fdisbull.cli import respond
    from tests.test_rtlink import authored

    path = tmp_path / 'sample.exe'
    path.write_bytes(authored())
    for changes in [{'overlay_id': True}, {'overlay_id': 1}, {'overlay_id': 4},
                    {'offset': -1}, {'offset': 32}, {'max_instructions': 4097},
                    {'max_bytes': 0}, {'max_bytes': 65537}, {'unexpected': True}]:
        reply = respond({'id': 17, 'method': 'rtlink-disasm',
                         'params': {'path': str(path), 'overlay_id': 2, **changes}})
        assert not reply['ok'] and reply['id'] == 17
    # Current validator requires a completely zeroed table terminator.
    damaged = bytearray(authored())
    damaged[240] = 1
    path.write_bytes(damaged)
    assert not respond({'method': 'rtlink-inspect', 'params': {'path': str(path)}})['ok']


def test_bounded_linear_json_and_discovery(tmp_path):
    from fdisbull.cli import respond
    from tests.test_rtlink import authored

    methods = respond({'method': 'help'})['result']['methods']
    assert {'rtlink-inspect', 'rtlink-disasm', 'rtlink-extract'} <= set(methods)
    path = tmp_path / 'sample.exe'
    path.write_bytes(authored())
    r = respond({'method': 'rtlink-disasm',
                 'params': {'path': str(path), 'overlay_id': 2, 'max_bytes': 1}})
    assert r['ok']
    view = r['result']
    assert view['decoded_bytes'] == view['selected_bytes'] == 1
    assert view['instructions'][0]['source_file_offset'] == 544


def test_failed_extraction_preserves_original_error_and_replacement(tmp_path, monkeypatch):
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    path = tmp_path / 'sample.exe'
    path.write_bytes(authored())
    original = rtlink_json._read
    for state in ('owned', 'missing', 'replaced'):
        dest = tmp_path / state
        def read(source):
            if dest.exists():
                if state != 'owned':
                    dest.rename(tmp_path / (state + '-moved'))
                if state == 'replaced':
                    dest.mkdir(mode=0o700)
                    (dest / 'unrelated').write_text('keep')
                raise ValueError('interrupted readback')
            return original(source)
        monkeypatch.setattr(rtlink_json, '_read', read)
        with pytest.raises(ValueError, match='interrupted readback'):
            rtlink_json.extract_rtlink(path, dest)
        if state == 'replaced':
            assert (dest / 'unrelated').read_text() == 'keep'
        else:
            assert not dest.exists()


def test_extraction_refuses_replaced_destination_during_readback(tmp_path, monkeypatch):
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    path = tmp_path / 'sample.exe'
    path.write_bytes(authored())
    dest = tmp_path / 'regions'
    moved = tmp_path / 'regions-created'
    original = rtlink_json._read
    calls = []

    def read(source):
        calls.append(source)
        if len(calls) == 2:
            dest.rename(moved)
            dest.mkdir(mode=0o700)
            (dest / 'sentinel').write_text('keep')
        return original(source)

    monkeypatch.setattr(rtlink_json, '_read', read)
    with pytest.raises(ValueError, match='Output directory changed during extraction'):
        rtlink_json.extract_rtlink(path, dest)
    assert len(calls) == 2
    assert {entry.name for entry in dest.iterdir()} == {'sentinel'}
    assert (dest / 'sentinel').read_text() == 'keep'
    assert moved.is_dir() and not any(moved.iterdir())


def test_extraction_refuses_replaced_output_file(tmp_path, monkeypatch):
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    path = tmp_path / 'sample.exe'
    path.write_bytes(authored())
    destination = tmp_path / 'regions'
    region = destination / 'root-image.raw'
    original = rtlink_json._read

    def changed(source):
        data = original(source)
        if region.exists():
            region.rename(tmp_path / 'saved-original')
            region.write_bytes(b'untouched replacement')
        return data

    monkeypatch.setattr(rtlink_json, '_read', changed)
    with pytest.raises(ValueError, match='Output file changed'):
        rtlink_json.extract_rtlink(path, destination)
    assert region.read_bytes() == b'untouched replacement'
    assert not (destination / 'rtlink-manifest.json').exists()


def test_extraction_checks_directory_after_manifest_write(tmp_path, monkeypatch):
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    path = tmp_path / 'input'
    path.write_bytes(authored())
    target, moved = tmp_path / 'out', tmp_path / 'moved'
    dump = rtlink_json.json.dump

    def move_after_dump(*args, **kwargs):
        dump(*args, **kwargs)
        target.rename(moved)
        target.mkdir(mode=0o700)
        (target / 'unrelated').write_text('not ours')

    monkeypatch.setattr(rtlink_json.json, 'dump', move_after_dump)
    with pytest.raises(ValueError, match='Output directory changed'):
        rtlink_json.extract_rtlink(path, target)
    assert (target / 'unrelated').read_text() == 'not ours'
    assert not (target / 'rtlink-manifest.json').exists()
    assert not any(moved.iterdir())


@pytest.mark.parametrize("change", ["in-place", "restored-mtime", "hard-link"])
def test_failed_readback_preserves_the_modified_inode(tmp_path, monkeypatch, change):
    import os
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    path = tmp_path / 'fixture.exe'
    path.write_bytes(authored())
    target = tmp_path / 'regions'
    entry = target / 'root-image.raw'
    original = rtlink_json._read
    edits = []

    def intervene(source):
        data = original(source)
        if entry.exists():
            prior = entry.stat()
            if change == 'hard-link':
                os.link(entry, tmp_path / 'additional-link')
            else:
                entry.write_bytes(b'X' * prior.st_size)
                if change == 'restored-mtime':
                    os.utime(entry, ns=(prior.st_atime_ns, prior.st_mtime_ns))
            assert os.path.samestat(prior, entry.stat())
            edits.append(entry.read_bytes())
        return data

    monkeypatch.setattr(rtlink_json, '_read', intervene)
    with pytest.raises(ValueError, match='Output file changed'):
        rtlink_json.extract_rtlink(path, target)
    assert len(edits) == 1 and entry.read_bytes() == edits[0]
    assert sorted(target.iterdir()) == [entry]


def test_output_with_same_metadata_must_still_match_source(tmp_path, monkeypatch):
    import os
    from fdisbull import rtlink_json
    from tests.test_rtlink import authored

    source = tmp_path / 'fixture.exe'
    source.write_bytes(authored())
    output = tmp_path / 'regions'
    region = output / 'root-image.raw'
    read = rtlink_json._read
    saved = {}

    class CoarseClock:
        def __getattr__(self, name):
            return getattr(os, name)

        def stat(self, name, **kwargs):
            current = os.stat(name, **kwargs)
            if name == region.name and saved and os.path.samestat(current, saved['before']):
                return saved['before']
            return current

        def fstat(self, fd):
            current = os.fstat(fd)
            if saved and os.path.samestat(current, saved['before']):
                return saved['before']
            return current

    def edit(path):
        data = read(path)
        if region.exists():
            saved['before'] = region.stat()
            region.write_bytes(b'X' * saved['before'].st_size)
        return data

    clock = CoarseClock()
    clock.supports_dir_fd = os.supports_dir_fd | {clock.stat}
    monkeypatch.setattr(rtlink_json, "os", clock)
    monkeypatch.setattr(rtlink_json, '_read', edit)
    with pytest.raises(ValueError, match='Output file changed'):
        rtlink_json.extract_rtlink(source, output)
    assert list(output.iterdir()) == [region]
    assert region.read_bytes() == b'X' * saved['before'].st_size
