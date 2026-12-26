"""Public WAD discovery, adapter isolation and budget boundaries, using authored data."""
import json
import struct

import pytest

from fdisbull.cli import main, parser, respond
from fdisbull.format_registry import identify_file
from fdisbull.media import extract_media, inspect_media, media_modules


def _wad_bytes(count, *, magic=b'PWAD', invalid=False):
    header = struct.pack('<4sii', magic, count, 12)
    entry = struct.pack('<ii8s', 12, 0, b'EMPTY')
    table = entry * count
    if invalid:
        table = table[:-16] + struct.pack('<ii8s', 1 << 30, 5, b'BAD')
    return header + table


@pytest.mark.parametrize('count,checked', [(0, True), (4095, True), (4096, True), (4097, False)])
def test_probe_table_budget_boundary(tmp_path, count, checked):
    path = tmp_path / 'unmarked.bin'
    path.write_bytes(_wad_bytes(count))
    result = identify_file(path)['identification']
    assert result['header_valid'] and not result['full_decode']
    assert result['metadata']['directory_checked'] is checked
    assert result['format_id'] == 'doom-wad'
    assert sum(m['module_id'] == 'doom-wad' for m in result['decoder_modules']) == 1


@pytest.mark.parametrize('raw', [
    b'PWAD', struct.pack('<4sii', b'IWAD', -1, 12),
    struct.pack('<4sii', b'IWAD', 1, -1) + bytes(16),
    _wad_bytes(2)[:-1], _wad_bytes(4096, invalid=True),
])
def test_probe_malformed_header_or_extent(tmp_path, raw):
    path = tmp_path / 'bad.wad'
    path.write_bytes(raw)
    assert identify_file(path)['identification']['status'] == 'recognized-invalid'


@pytest.mark.parametrize('raw', [_wad_bytes(4097, invalid=True), _wad_bytes(20001)])
def test_deferred_table_does_not_qualify_media(tmp_path, raw):
    path = tmp_path / 'deferred.wad'
    path.write_bytes(raw)
    report = identify_file(path)['identification']
    assert report['header_valid'] and not report['metadata']['directory_checked']
    assert any('unchecked' in warning for warning in report['warnings'])
    with pytest.raises(ValueError):
        inspect_media(path, adapter='doom-wad', limit=1)


def test_cli_and_json_forward_the_same_page_and_dependencies(tmp_path, capsys):
    path = tmp_path / 'a.wad'
    base = tmp_path / 'base.wad'
    path.write_bytes(_wad_bytes(3))
    base.write_bytes(_wad_bytes(1, magic=b'IWAD'))
    params = dict(path=str(path), adapter='doom-wad', base_wad=str(base), start=1, limit=1)
    assert main(['media-inspect', str(path), '--adapter', 'doom-wad', '--start', '1',
                 '--limit', '1', '--base-wad', str(base)]) == 0
    cli = json.loads(capsys.readouterr().out)
    reply = respond({'method': 'media-inspect', 'params': params})
    assert reply['ok'] and cli['result'] == reply['result']
    result = reply['result']
    assert result['start'] == '0x1' and result['next_start'] == 2
    assert [item['id'] for item in result['members']] == ['lump:1']
    assert [item['role'] for item in result['inputs']] == ['base', 'primary']


@pytest.mark.parametrize('adapter', ['mz-envelope', 'mads-hag'])
def test_foreign_wad_parameters_are_never_ignored(tmp_path, adapter):
    for extra in ({'base_wad': 'x'}, {'start': 0}, {'limit': 1}):
        with pytest.raises(ValueError, match='only supported by doom-wad'):
            inspect_media(tmp_path / 'unused', adapter=adapter, **extra)
    for extra in ({'base_wad': 'x'}, {'palette': 0}, {'wad_mode': 'raw'}):
        with pytest.raises(ValueError, match='only supported by doom-wad'):
            extract_media(tmp_path / 'unused', tmp_path / 'out', adapter=adapter,
                          member='x', **extra)
    assert not (tmp_path / 'out').exists()


def test_export_default_and_manifest_inclusive_budget(tmp_path):
    tmp_path.chmod(0o700)
    path = tmp_path / 'three.wad'
    path.write_bytes(_wad_bytes(3))
    options = parser().parse_args(['media-extract', str(path), 'out', '--adapter',
                                   'doom-wad', '--member', 'all'])
    assert options.media_max_output_bytes == 64 * 1024 * 1024
    assert options.palette is None and options.wad_mode is None
    assert [m['dependencies'] for m in media_modules()['modules']
            if m['name'] == 'doom-wad'] == [['Pillow']]

    def export(name, budget):
        return extract_media(path, tmp_path / name, adapter='doom-wad', member='all',
                             wad_mode='raw', max_output_bytes=budget)

    # The numeric budget is itself serialized. Keep its decimal width constant.
    first = export('initial', 9999)
    size = sum(p.stat().st_size for p in (tmp_path / 'initial').rglob('*') if p.is_file())
    assert 1000 < size < 9999 and first['output_bytes'] == size
    assert export('exact', size)['output_bytes'] == size
    with pytest.raises(ValueError, match='budget'):
        export('short', size - 1)
    assert not (tmp_path / 'short').exists()
