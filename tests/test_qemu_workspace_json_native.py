"""One public JSON server, one FreeDOS file program and explicit host exports."""
from hashlib import sha256
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.dos_workspace_fixture import workspace_probe
from test_qemu_dos_workspace_native import _inputs
from test_qemu_game_cli_native import _end, _server


def _identity(matches):
    if not matches:
        pytest.fail('Workspace, generation or receipt identity changed')


def _published(receipt, generation, path, target, data):
    _identity(receipt['generation'] == generation and receipt['dos_path'] == path)
    assert receipt['durable'] is True and receipt['size'] == len(data)
    assert receipt['sha256'] == digest(target) == sha256(data).hexdigest()
    assert target.read_bytes() == data


def test_public_workspace_json_seal_edit_keep_and_export(tmp_path, record_property):
    runtime = _inputs()
    build, folder, output = (tmp_path / name for name in ('build', 'input', 'output'))
    for directory in (build, folder, output):
        directory.mkdir()
    code, offsets = workspace_probe(build, runtime['NASM'])
    program = folder / 'PROBE.COM'
    program.write_bytes(code)
    (folder / 'EXIST.BIN').write_bytes(b'ABCD')
    (folder / 'GONE.BIN').write_bytes(b'original')
    original = {p.name: digest(p) for p in folder.iterdir()}
    database = tmp_path / 'workspace.fdb'
    with Project.create(database, program, image='com') as project:
        assert project.meta['source_sha256'] == original[program.name]
    occupied = output / 'TAKEN.DAT'
    occupied.write_bytes(b'preserve')
    guest = bytes.fromhex('1000ff41')
    retained = []
    with _server(database, tmp_path / 'server.log', retained) as (invoke, request):
        run = invoke('debug-launch', backend='qemu-dos', executable=runtime['qemu'],
                     game_dir=str(folder), freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                     dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'], qemu_transport='pipe',
                     qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                     qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=60000)['run']

        def workspace(action, **params):
            return invoke('debug-workspace-' + action, run=run, **params)

        def refused(action, message, kind='ValueError', **params):
            reply = request('debug-workspace-' + action, project=str(database), run=run, **params)
            if reply['ok'] or reply['error']['type'] != kind or message not in reply['error']['message']:
                pytest.fail('Expected workspace ' + action + ' refusal for ' + message)

        def files(view='effective', **params):
            rows = workspace('files', view=view, **params)['entries']
            return {row['dos_path']: row for row in rows}

        def read(path, expected, generation):
            result = workspace('read', path=path, generation=generation)
            _identity(result['generation'] == generation and result['dos_path'] == path)
            assert 'data' not in result and result['size'] == len(expected)
            assert result['sha256'] == sha256(expected).hexdigest()
            if bytes.fromhex(result['data_hex']) != expected:
                pytest.fail('JSON file bytes differ from the selected generation')

        def park(label):
            pc = base + offsets[label]
            point = invoke('debug-breakpoint', run=run, address=hex(pc))['breakpoint_id']
            stop = invoke('debug-run', run=run, timeout_ms=20000)
            assert stop['outcome'] == 'breakpoint'
            _identity(point in stop['session']['stop_reason']['breakpoint_ids'])
            assert int(stop['registers']['linear_pc'], 0) == pc
            invoke('debug-delete-breakpoint', run=run, breakpoint_id=point)

        def memory(label, length):
            result = invoke('debug-memory', run=run, address=hex(base + offsets[label]),
                            space='physical', length=length)
            return bytes.fromhex(result['hex'])

        try:
            base = int(invoke('debug-registers', run=run)['linear_pc'], 0)
            initial = workspace('status')
            assert initial['active'] and initial['mode'] == 'checkpointed' and 'guest_files' not in initial
            assert initial['source_sha256'] == original[program.name]
            parent = initial['generation']['artifact']
            assert set(files()) == set(original) and not files('diff')
            park('open_ready')
            positions = workspace('status', include_guest_files=True)['guest_files']
            cursor, = [c for c in positions['cursors'] if c['dos_name'] == 'EXIST.BIN']
            assert (cursor['position'], cursor['size'], cursor['path']) == (2, 4, None)
            attested = output / 'SAVED.DAT'
            refused('save-output', 'ordinary open files', path='RENAMED.DAT',
                    new_destination=str(attested), closed_and_flushed=True)
            assert not attested.exists()
            refused('edit', 'changed before write', operation='write-range', generation=parent,
                    path='EXIST.BIN', offset=2, data_hex='5859', expected_sha256='0' * 64)

            # Its hex encoding alone fills the server's 32 KiB inline budget.
            # _server retrieves the retained reply in bounded output-read pages.
            staged = bytes(range(256)) * 64
            edit = workspace('edit', generation=parent, operation='create',
                             path='STAGED.BIN', data_hex=staged.hex())
            _identity(edit['parent_generation'] == parent)
            assert not edit['active'] and edit['guest_create_provenance'] is False
            child = edit['generation']['artifact']
            _identity(child != parent and workspace('status')['generation']['artifact'] == parent)
            assert files(generation=child)['STAGED.BIN']['origin'] == 'new'
            read('STAGED.BIN', staged, child)
            assert retained.count('debug-workspace-read') == 1
            refused('read', 'absent', path='STAGED.BIN')
            read('EXIST.BIN', b'ABCD', parent)

            park('done')
            assert memory('status', 2) == b'\xef\xbe'
            assert memory('first_read', 2) + memory('second_read', 2) == b'ABCD'
            results = struct.unpack('<20H', memory('results', 40))
            assert all(not flags & 1 for flags in results[1::2]) and results[12] == len(guest)
            closed = workspace('status', include_guest_files=True)['guest_files']
            assert closed['system_open_file_entries'] == closed['system_dirty_buffers'] == 0
            assert not closed['cursors'] and closed['flush_boundary'] == 'unknown'
            # DOS has closed and flushed the new file, but reads still select
            # the preceding sealed disk until a full checkpoint is requested.
            assert set(files()) == set(original)
            refused('read', 'absent', path='RENAMED.DAT')
            refused('save-output', 'closed_and_flushed', path='RENAMED.DAT', new_destination=str(attested))
            seal = workspace('seal', name='explicit.qcow2', timeout_ms=60000)
            current = seal['workspace']['generation']['artifact']
            _identity(current not in (parent, child) and workspace('status')['generation']['artifact'] == current)
            assert set(files('base')) == set(original)
            assert set(files()) == {'PROBE.COM', 'EXIST.BIN', 'RENAMED.DAT'}
            diff = files('diff')
            assert diff['GONE.BIN']['after'] is None and diff['GONE.BIN']['before']['sha256'] == original['GONE.BIN']
            assert diff['RENAMED.DAT']['before'] is None and diff['RENAMED.DAT']['after']['origin'] == 'unproven'
            read('RENAMED.DAT', guest, current)
            read('GONE.BIN', b'original', parent)
            refused('read', 'absent', path='RENAMED.DAT', generation=child)

            exported, kept = output / 'COPY.DAT', output / 'KEPT.BIN'
            refused('export', 'already exists', 'FileExistsError', path='RENAMED.DAT',
                    generation=current, new_destination=str(occupied))
            refused('keep', 'witnessed new', path='RENAMED.DAT', generation=current, new_destination=str(kept))
            assert occupied.read_bytes() == b'preserve' and not kept.exists()
            copy = workspace('export', path='RENAMED.DAT', generation=current, new_destination=str(exported))
            keep = workspace('keep', path='STAGED.BIN', generation=child, new_destination=str(kept))
            _published(copy, current, 'RENAMED.DAT', exported, guest)
            _published(keep, child, 'STAGED.BIN', kept, staged)
            saved = workspace('save-output', path='RENAMED.DAT', new_destination=str(attested),
                              closed_and_flushed=True, timeout_ms=60000)
            assert saved['provenance'] == 'caller-attested' and saved['closed_and_flushed_attested']
            assert not saved['guest_create_provenance'] and saved['source_origin'] == 'unproven'
            for observation in (saved['file_state_before'], saved['file_state_after']):
                assert observation['ordinary_open_count'] == observation['dirty_buffer_count'] == 0
            _published(saved['export'], saved['generation']['artifact'], 'RENAMED.DAT', attested, guest)
            assert int(invoke('debug-registers', run=run)['linear_pc'], 0) == base + offsets['done']
            done = invoke('debug-run', run=run, timeout_ms=10000)
            assert done['outcome'] == 'guest_exit' and done['process']['termination']['code'] == 42
        finally:
            _end(invoke, run)
        artifacts = {row['id']: row for row in invoke('debug-artifacts', run=run)['artifacts']}
        assert artifacts[seal['checkpoint']]['kind'] == 'state'
        _identity(saved['checkpoint']['artifact'] != seal['checkpoint'])
        assert artifacts[saved['checkpoint']['artifact']]['sha256'] == saved['checkpoint']['sha256']
        assert artifacts[saved['artifact']]['kind'] == 'workspace-output-receipt'
        exports = [row for row in artifacts.values() if row['kind'] == 'workspace-export-receipt']
        _identity([row['id'] for row in exports] == [item['artifact'] for item in (copy, keep, saved['export'])])
    assert {p.name: digest(p) for p in folder.iterdir()} == original
    assert {p.name for p in output.iterdir()} == {'TAKEN.DAT', 'COPY.DAT', 'KEPT.BIN', 'SAVED.DAT'}
    assert occupied.read_bytes() == b'preserve'
    record_property('source_sha256', original[program.name])
    record_property('guest_output_sha256', digest(attested))
    record_property('staged_output_sha256', digest(kept))
    record_property('durable_exports', len(exports))
    record_property('paged_file_reads', retained.count('debug-workspace-read'))
