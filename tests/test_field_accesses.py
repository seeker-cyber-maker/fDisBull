"""Record field offsets are searchable without knowing the record's address.

The LE program is authored here; no game bytes are involved.
"""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from fdisbull.cli import respond
from fdisbull.project import Project
from test_le_loader import le_file

FIELD, TABLE = 0x4c, 0x2004c


def offset32(source, target_object, target):
    return struct.pack('<BBhBH', 7, 0, source, target_object, target)


def le_program(*, relocated=True):
    """An entry that calls one routine directly and one through a pointer."""
    code, fixups = bytearray(), []

    def emit(raw, relocation=None):
        if relocation is not None:
            position, target = relocation
            if relocated:
                fixups.append(offset32(len(code) + position, 2, target))
            raw = bytearray(raw)
            if not relocated:
                struct.pack_into('<I', raw, position, 0x20000 + target)
        code.extend(raw)

    emit(b'\xe8' + struct.pack('<i', 0x40 - 5))          # 10000 call 10040
    emit(bytes.fromhex('ff1500000000'), (2, 0))          # 10005 call [20000]
    emit(b'\xc3')
    code.extend(b'\xcc' * (0x40 - len(code)))
    emit(bytes.fromhex('8b434c'))                        # 10040 mov eax,[ebx+4c]
    emit(bytes.fromhex('89464c'))                        # 10043 mov [esi+4c],eax
    emit(bytes.fromhex('66ff874c000000'))                # 10046 inc word [edi+4c], 32-bit form
    emit(bytes.fromhex('8b44814c'))                      # 1004d mov eax,[ecx+eax*4+4c]
    emit(bytes.fromhex('8b048500000000'), (3, 0x4c))     # 10051 mov eax,[eax*4+2004c]
    emit(bytes.fromhex('8b8300000000'), (2, 0x4c))       # 10058 mov eax,[ebx+2004c]
    emit(bytes.fromhex('8d434c'))                        # 1005e lea eax,[ebx+4c]
    emit(bytes.fromhex('8b44244c'))                      # 10061 mov eax,[esp+4c]
    emit(bytes.fromhex('8b454c'))                        # 10065 mov eax,[ebp+4c]
    emit(bytes.fromhex('8b434a'))                        # 10068 mov eax,[ebx+4a]
    emit(bytes.fromhex('8b4350'))                        # 1006b mov eax,[ebx+50]
    emit(bytes.fromhex('8b43f8'))                        # 1006e mov eax,[ebx-8]
    emit(bytes.fromhex('a190000000'))                    # 10071 mov eax,[90], no register
    emit(b'\xc3')
    code.extend(b'\xcc' * (0x80 - len(code)))
    emit(bytes.fromhex('80634cfec3'))                    # 10080 and byte [ebx+4c],fe
    data = struct.pack('<I', 0 if relocated else 0x10080) + bytes(0x100)
    pages = [b''.join(fixups), offset32(0, 1, 0x80)] if relocated else [b'', b'']
    return le_file(code=bytes(code), data=data, fixups=pages)


def build(tmp_path, **options):
    source = tmp_path / 'authored.exe'
    source.write_bytes(le_program(**options))
    project = Project.create(tmp_path / 'program.fdb', source)
    assert project.analyze(max_instructions=500)['stable']
    return project


@pytest.fixture
def program(tmp_path):
    with build(tmp_path) as project:
        yield project


def sources(result, kind=None):
    return [int(i['source'], 16) for i in result['items'] if kind in (None, i['kind'])]


FIELD_USES = [0x10040, 0x10043, 0x10046, 0x1004d, 0x1005e, 0x10068, 0x10080]


def test_address_query_no_longer_hides_field_uses_silently(program):
    result = program.memory_accesses(FIELD, include_unresolved=False)
    # The reported gap: nothing is returned, although seven operands use 4Ch.
    assert result['items'] == [] and result['unresolved_candidates'] == 0
    assert result['unresolved_excluded'] >= len(FIELD_USES)
    assert any('left out' in w for w in result['warnings'])
    everything = program.memory_accesses(FIELD)
    assert everything['unresolved_candidates'] == result['unresolved_excluded']
    assert everything['unresolved_excluded'] == 0


def test_address_outside_the_image_points_to_the_field_query(program):
    hint = 'use field-accesses'
    assert any(hint in w for w in program.memory_accesses(0x3000)['warnings'])
    assert not any(hint in w for w in program.memory_accesses(0x20000)['warnings'])


def test_field_query_finds_every_use_and_separates_other_constants(program):
    result = program.field_accesses(FIELD)
    assert sources(result, 'field_offset') == FIELD_USES
    assert sources(result, 'stack_slot') == [0x10061]
    assert sources(result, 'ambiguous') == [0x10065]
    assert result['counts'] == dict(field_offset=7, ambiguous=1, global_table=0, stack_slot=1)
    assert [i['kind'] for i in result['items'][:7]] == ['field_offset'] * 7
    tables = program.field_accesses(TABLE)
    assert sources(tables, 'global_table') == [0x10051, 0x10058] and tables['total'] == 2
    assert all('relocates' in i['reason'] for i in tables['items'])


def test_fixups_outrank_a_mapped_looking_value(tmp_path):
    # Without fixups, the same constants are still recognised as mapped addresses.
    with build(tmp_path, relocated=False) as project:
        tables = project.field_accesses(TABLE)
        assert sources(tables, 'global_table') == [0x10051, 0x10058]
        assert all('mapped address' in i['reason'] for i in tables['items'])


def test_unrelocated_mapped_value_in_a_relocated_program_is_ambiguous(tmp_path):
    # mov eax,[ebx+20010] with no fixup, beside mov eax,[20000] with one.
    source = tmp_path / 'authored.exe'
    source.write_bytes(le_file(code=bytes.fromhex('8b8310000200a100000000c3'), data=bytes(64),
                               fixups=[offset32(7, 2, 0), b'']))
    with Project.create(tmp_path / 'program.fdb', source) as project:
        project.analyze(max_instructions=50)
        item, = project.field_accesses(0x20010)['items']
        assert item['kind'] == 'ambiguous' and 'does not relocate' in item['reason']


def test_absolute_address_is_left_to_the_address_query(program):
    assert program.field_accesses(0x90)['total'] == 0
    item, = program.memory_accesses(0x90, include_unresolved=False)['items']
    assert item['source'] == '0x10071'


def test_width_size_access_and_negative_offsets(program):
    assert 0x10068 in sources(program.field_accesses(0x4d))        # dword at 4A..4D
    assert 0x10068 not in sources(program.field_accesses(0x4e))
    assert 0x1006b not in sources(program.field_accesses(FIELD, size=4))
    assert 0x1006b in sources(program.field_accesses(FIELD, size=5))
    writes = program.field_accesses(FIELD, access='write', kind='field_offset')
    assert sources(writes) == [0x10043, 0x10046, 0x10080]
    assert sources(program.field_accesses(FIELD, access='address_only')) == [0x1005e]
    for spelling in (-8, '-0x8', 0xfffffff8):
        item, = program.field_accesses(spelling)['items']
        assert item['source'] == '0x1006e' and item['displacement'] == -8


def test_paging_filter_and_persisted_facts_agree(program):
    full = program.field_accesses(FIELD)
    assert full['facts_source'] == 'persisted'
    pages = [program.field_accesses(FIELD, limit=4, offset=n) for n in (0, 4, 8)]
    assert [i for page in pages for i in page['items']] == full['items']
    assert [page['has_more'] for page in pages] == [True, True, False]
    filtered = program.field_accesses(FIELD, kind='stack_slot')
    assert filtered['total'] == 1 and filtered['counts'] == full['counts']
    with program.transaction(True):
        program.db.execute('UPDATE analysis_facts_revision SET revision=0')
    changes = program.db.total_changes
    fallback = program.field_accesses(FIELD)
    assert fallback['facts_source'] == 'decoded_stored_instructions'
    assert fallback['items'] == full['items'] and program.db.total_changes == changes


def test_unreached_code_is_reported_rather_than_implied_absent(tmp_path):
    # ret; then an unreferenced mov eax,[ebx+4c]; ret
    source = tmp_path / 'code.bin'
    source.write_bytes(bytes.fromhex('c38b434cc3'))
    with Project.create(tmp_path / 'code.fdb', source, arch='x86', bits=32, base=0x1000) as project:
        project.analyze()
        result = project.field_accesses(FIELD)
        assert result['total'] == 0
        assert result['coverage'] == dict(executable_bytes=5, decoded_bytes=1, undecoded_bytes=4)
        assert any('4 of 5 executable bytes are not decoded' in w for w in result['warnings'])


def test_small_mapped_constants_and_16_bit_code_stay_ambiguous(tmp_path):
    source = tmp_path / 'code.bin'
    source.write_bytes(bytes.fromhex('8b434cc3') + bytes(0x100))
    with Project.create(tmp_path / 'low.fdb', source, arch='x86', bits=32, base=0) as project:
        project.analyze()
        item, = project.field_accesses(FIELD)['items']
        assert item['kind'] == 'ambiguous' and 'also a mapped address' in item['reason']
    source = tmp_path / 'small.com'
    source.write_bytes(bytes.fromhex('8b474cc3'))                  # mov ax,[bx+4c]
    with Project.create(tmp_path / 'com.fdb', source, image='com') as project:
        project.analyze()
        item, = project.field_accesses(FIELD)['items']
        assert item['kind'] == 'ambiguous' and '16-bit' in item['reason']


@pytest.mark.parametrize('params', [dict(field='x'), dict(field=True), dict(field=1 << 32), dict(field=0, size=0),
                                    dict(field=0, access='execute'), dict(field=0, kind='struct')])
def test_invalid_queries_are_rejected(program, params):
    with pytest.raises(ValueError):
        program.field_accesses(**params)


def test_public_method_and_command_line(program):
    path = str(program.path)
    reply = respond(dict(method='field-accesses', params=dict(project=path, field='0x4c', kind='field_offset')))
    assert reply['ok'], reply
    assert sources(reply['result']) == FIELD_USES
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
    for extra, expected in ([('--access', 'write', '--kind', 'field_offset', '--limit', '2', '0x4c'), [0x10043, 0x10046]],
                            [('--', '-0x8'), [0x1006e]]):
        run = subprocess.run([sys.executable, '-m', 'fdisbull', 'field-accesses', path, *extra],
                             env=env, capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr + run.stdout
        assert sources(json.loads(run.stdout)['result']) == expected
