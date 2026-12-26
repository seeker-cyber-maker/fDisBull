"""Both backends read a synthetic save layout without leaving COM entry."""
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_deterministic import require_same_draw_stop
from fdisbull.serializer_candidates import extract_serializer_candidates
from fdisbull.serializer_discovery import discover_serializer_calls
from fdisbull.z_controller import ZController
from test_serializer_discovery import BASE, fixture, p32, reader_for


# The only reachable instruction loops at entry. The flat32 sample after
# it is inert test data. Nothing resumes either executable in this test.
ENTRY = bytes.fromhex('ebfe')
CASES = [
    pytest.param('FDISBULL_DOSBOX', dict(backend='dosbox'), id='dosbox'),
    *(pytest.param('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN',
                   dict(backend='rust-dos', deterministic=clock, real_mode=real, native_extensions=native),
                   id='-'.join(('fork' if native else 'standard', 'real' if real else 'v86',
                                'deterministic' if clock else 'ordinary')))
      for clock in (False, True) for native in (False, True) for real in (False, True)),
]


def open_layout(root, exe, options, data):
    root.mkdir()
    game = root / 'game'
    game.mkdir()
    binary = game / 'TABLE.COM'
    binary.write_bytes(ENTRY + data)
    db, actions = root / 'table.fdb', root / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    with Project.create(db, binary, image='com') as project:
        project.analyze()
    return ZController.open(db, exe, game, actions, debugger_options=options)


def layout(root, exe, options):
    data, code = fixture()
    # Ask the selected loader where it puts this image. Build a separate
    # image with four relocated data constants and verify its address.
    with open_layout(root / 'placement', exe, options, data) as owner:
        base = owner.ctx.d.runtime_base + len(ENTRY)
    for offset in (0x4000, 0x4040, 0x6000, 0x6004):
        assert data.count(p32(BASE + offset)) == 1
        data = data.replace(p32(BASE + offset), p32(base + offset))
    span = [[base, base + len(code)]]
    discovery = dict(ranges=[[base, base + len(data)]], code_ranges=span,
                     filenames=['actors.dat', 'worlds.dat'], file_sizes={'actors.dat': 68, 'worlds.dat': 148})
    candidates = dict(ranges=span, code_base=base, serializers=[
        dict(entry=base + 0x2000, operation='write', filename='eax', length='ebx', buffer='edx')])
    return data, base, discovery, candidates


@pytest.mark.parametrize('variable,options', CASES)
def test_save_layout_at_startup(tmp_path, variable, options):
    exe = os.environ.get(variable)
    if not exe:
        pytest.skip(f'requires {variable}')
    data, base, discovery, candidates = layout(tmp_path, exe, options)
    read, _ = reader_for(data, base)
    with open_layout(tmp_path / 'inspection', exe, options, data) as owner:
        session = owner.ctx.d
        assert session.runtime_base + len(ENTRY) == base
        initial = session.status()
        listed = owner.handle(dict(verb='list'))['result']['builtins']
        for verb, params, analyze in [('serializer-discovery', discovery, discover_serializer_calls),
                                      ('serializer-candidates', candidates, extract_serializer_candidates)]:
            assert verb in listed
            reply = owner.handle(dict(verb=verb, params=params))
            assert reply['ok'], reply
            result = reply['result']
            raw = json.loads(Path(result['path']).read_text())
            assert raw == owner.ctx.state[verb.replace('-', '_')] == analyze(read, **params)
            assert not raw['issues']
            if verb == 'serializer-discovery':
                assert result['call_count'] == 2 and result['serializer_targets'][0]['entry'] == base + 0x2000
            else:
                assert result['candidate_count'] == 2
                assert [(c['filename']['text'], c['length']) for c in raw['candidates']] == [
                    ('actors.dat', 68), ('worlds.dat', 148)]
            final = session.status()
            if options['backend'] == 'dosbox':
                assert final['state_revision'] == initial['state_revision']
            else:
                require_same_draw_stop(initial, final, verb)
