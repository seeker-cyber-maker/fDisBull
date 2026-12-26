"""Authored resource fixtures only; no Doom asset bytes or game-derived constants."""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import wave

from PIL import Image
import pytest

from fdisbull import wad_codecs as codec
from fdisbull.wad_archive import WadArchive
from fdisbull.wad_media import extract_wad_media, inspect_wad_media


def wad(rows, *, kind=b'PWAD', gaps=b''):
    body = bytearray(gaps)
    entries = bytearray()
    for name, payload in rows:
        name = name if isinstance(name, bytes) else name.encode('ascii')
        entries.extend(struct.pack('<ii8s', 12 + len(body), len(payload), name))
        body.extend(payload)
    return kind + struct.pack('<ii', len(rows), 12 + len(body)) + body + entries + b'trailing'


def patch(columns=(((0, b'\x01\xff'),), ((1, b'\x03'),)), height=3, left=-7, top=9):
    header = bytearray(struct.pack('<HHhh', len(columns), height, left, top))
    stream = bytearray()
    for posts in columns:
        header += struct.pack('<I', 8 + 4 * len(columns) + len(stream))
        for y, values in posts:
            stream += bytes((y, len(values), 99)) + values + b'\x55'
        stream += b'\xff'
    return bytes(header + stream)


def palettes(n=1):
    return b''.join(bytes((i, (i + k) % 256, 255 - i)) for k in range(n) for i in range(256))


def pnames(names=('PART',)):
    return struct.pack('<i', len(names)) + b''.join(x.encode().ljust(8, b'\0') for x in names)


def textures(parts=((0, 0, 0, 0, 0),), width=3, height=3, name=b'TESTWALL'):
    definition = struct.pack('<8sIhhIh', name, 0, width, height, 0, len(parts))
    definition += b''.join(struct.pack('<5h', *row) for row in parts)
    return struct.pack('<ii', 1, 8) + definition


def mus(events=b'\x90\xbc\x64\x0a\x80\x3c\x05\x60', instruments=(3,)):
    start = 16 + 2 * len(instruments)
    return b'MUS\x1a' + struct.pack('<6H', len(events), start, 1, 0, len(instruments), 0) + struct.pack('<'+'H'*len(instruments), *instruments) + events


def fixture_rows():
    return [('PLAYPAL', palettes(2)), ('COLORMAP', bytes(range(256))),
            ('PNAMES', pnames()), ('TEXTURE1', textures()),
            ('P_START', b''), ('PART', patch()), ('P_END', b''),
            ('S_START', b''), ('TESTA2A8', patch()), ('S_END', b''),
            ('F_START', b''), ('FLOOR', bytes(range(256))*16), ('F_END', b''),
            ('DSBEEP', struct.pack('<HHI', 3, 11025, 64)+bytes(range(64))),
            ('DPBEEP', struct.pack('<HH',0,3)+b'\x00\x01\x02'), ('D_SONG', mus()),
            ('ENDOOM', b'A\x9e'*2000), ('GENMIDI', b'#OPL_II#'+bytes(175*36)),
            ('DMXGUS', b'0,0,0,0,0,0,PIANO\r\n'), ('DEMO1', b'opaque')]


def source(tmp_path, rows=None):
    tmp_path.chmod(0o700)
    p = tmp_path/'test.wad'
    p.write_bytes(wad(fixture_rows() if rows is None else rows, gaps=b'unreferenced'))
    return p


def manifest(root):
    return json.loads((root/'wad-manifest.json').read_text())


def test_patch_exact_pixels_transparency_and_offsets():
    image = codec.decode_patch(patch())
    assert (image.width,image.height,image.left,image.top)==(2,3,-7,9)
    assert image.indices == bytes([1,0,255,3,0,0])
    assert image.opacity == bytes([255,0,255,255,0,0])
    decoded = Image.open(io.BytesIO(image.png(palettes())))
    assert decoded.mode=='RGBA' and decoded.getpixel((0,1))==(255,255,0,255)
    assert decoded.getpixel((1,0))[3]==0


def test_patch_overlap_and_aliased_columns():
    p=patch((((0,b'\x01\x02'),(1,b'\x04')),),height=3)
    assert codec.decode_patch(p).indices == bytes([1,4,0])
    # Two columns deliberately point to the same post stream.
    p=bytearray(patch()); p[12:16]=p[8:12]
    img=codec.decode_patch(bytes(p))
    assert img.indices==bytes([1,1,255,255,0,0])


def test_explicit_tall_patch_not_silently_assumed():
    p=patch((((200,b'\x05'),(50,b'\x09')),),height=300)
    assert codec.decode_patch(p).indices[50]==9
    assert codec.decode_patch(p,tall=True).indices[250]==9


@pytest.mark.parametrize('data',[b'',b'1234567',struct.pack('<HHhhI',0,1,0,0,12),
    struct.pack('<HHhhI',8193,1,0,0,12),struct.pack('<HHhhI',1,1,0,0,0),
    struct.pack('<HHhhI',1,1,0,0,12)+b'\x00\x02\x00\x01\x02\x00\xff',
    patch()[:-1]])
def test_patch_invalid(data):
    with pytest.raises(codec.WadDecodeError): codec.decode_patch(data)


def test_flat_and_colormap():
    raw=bytes(range(256))*16
    assert codec.decode_flat(raw).indices==raw
    assert codec.decode_flat(raw).opacity==b'\xff'*4096
    assert codec.decode_colormaps(raw)==[list(range(256))]*16
    with pytest.raises(ValueError): codec.decode_flat(raw[:-1])
    with pytest.raises(ValueError): codec.decode_colormaps(b'')


@pytest.mark.parametrize('size',[0,1,767,769,768*257])
def test_palette_invalid(size):
    with pytest.raises(ValueError): codec.decode_palettes(bytes(size))


def test_texture_clipping_and_transparency():
    a=codec.decode_patch(patch())
    definition=codec.decode_textures(textures(parts=((-1,0,0,0,0),(0,0,0,0,0)),width=2,height=3))[0]
    image=codec.compose_texture(definition,[a,a])
    assert image.indices==bytes([1,0,255,3,0,0])
    assert image.opacity==bytes([255,0,255,255,0,0])
    # Patch header origin is deliberately not applied to texture placements.
    assert image.indices[0]==1


@pytest.mark.parametrize('data',[b'',struct.pack('<i',-1),struct.pack('<ii',1,0),textures()[:-1],
    textures(parts=((0,0,-1,0,0),)), textures(width=0)])
def test_invalid_texture_table(data):
    with pytest.raises(ValueError):codec.decode_textures(data)


@pytest.mark.parametrize('data',[b'',struct.pack('<i',-1),struct.pack('<i',2)+b'12345678'])
def test_invalid_pnames(data):
    with pytest.raises(ValueError):codec.decode_pnames(data)


def test_dmx_samples_preserved_and_wav():
    raw=bytes(range(64));info,samples=codec.decode_dmx(struct.pack('<HHI',3,12345,64)+raw+b'extra')
    assert samples==raw and info['trailing_bytes']==5 and info['dmx_playback_slice']==[16,48]
    with wave.open(io.BytesIO(codec.pcm_wav(samples,12345))) as audio:
        assert audio.getparams()[:4]==(1,1,12345,64)
        assert audio.readframes(64)==raw


@pytest.mark.parametrize('data',[b'',struct.pack('<HHI',2,11025,0),struct.pack('<HHI',3,0,0),struct.pack('<HHI',3,1,9)+b'a'])
def test_invalid_dmx(data):
    with pytest.raises(ValueError):codec.decode_dmx(data)


def test_short_dmx_not_promoted_to_playback():
    info,raw=codec.decode_dmx(struct.pack('<HHI',3,11025,10)+bytes(10))
    assert len(raw)==10 and info['dmx_playback_slice'] is None


def test_pc_speaker_and_instruments_and_text():
    assert codec.decode_pc_speaker(struct.pack('<HH',0,2)+b'\x00\x7f')['codes']==[0,127]
    with pytest.raises(ValueError):codec.decode_pc_speaker(struct.pack('<HH',0,3)+b'a')
    instruments=codec.decode_genmidi(b'#OPL_II#'+bytes(175*36))
    assert len(instruments['instruments'])==175 and not instruments['names_present']
    with pytest.raises(ValueError):codec.decode_genmidi(b'#OPL_II#')
    screen=codec.decode_endoom(b'\x1b\x9e'*2000)
    assert screen['cells'][0]['glyph']=='←' and '\x1b' not in screen['text']
    assert screen['cells'][0]['foreground']==14 and screen['cells'][0]['blink']


def test_mus_timing_velocity_and_midi_independent_reader():
    mido=pytest.importorskip('mido')
    score=codec.decode_mus(mus())
    assert [(x['event'],x['tick']) for x in score['events']]==[('note_on',0),('note_off',10),('end',15)]
    midi=mido.MidiFile(file=io.BytesIO(codec.mus_midi(score)))
    assert midi.type==0 and midi.ticks_per_beat==70
    assert abs(midi.length-15/140)<1e-12
    assert midi.tracks[0][1].note==60 and midi.tracks[0][1].velocity==100


def test_mus_controller_pitch_percussion_and_velocity_reuse():
    events=bytes([0x1f,0xbc,40, 0x1f,61, 0x2f,128, 0x4f,0,4, 0x4f,3,255, 0x3f,11, 0x60])
    score=codec.decode_mus(mus(events))
    assert score['events'][1]['velocity']==40
    assert score['events'][2]['value']==8192
    assert score['warnings'][0]['raw_value']==255
    midi=codec.mus_midi(score)
    assert b'\x99\x3c\x28' in midi and b'\xb9\x07\x7f' in midi


@pytest.mark.parametrize('events',[b'',b'\x50',b'\x70',b'\x10',b'\x30\x09',b'\x40\x0a\x01',b'\x90\x3c'+b'\x80'*4,b'\x90\x3c\x01'])
def test_invalid_mus(events):
    with pytest.raises(ValueError):codec.decode_mus(mus(events))


def test_mus_long_delay_and_source_end():
    score=codec.decode_mus(mus(b'\x90\x3c\x81\x00\x60'))
    assert score['total_ticks']==128
    assert codec.inspect_midi(codec.mus_midi(score))['tracks']==1
    with pytest.raises(ValueError):codec.inspect_midi(b'MThd')


def test_directory_aliases_zero_and_duplicates():
    data=bytearray(wad([('X',b'AB'),('X',b''),('../bad',b'AB')]))
    n,d=struct.unpack_from('<ii',data,4)
    struct.pack_into('<i',data,d+32,12)
    archive=WadArchive.parse(bytes(data))
    assert archive.last('x').index==1
    assert archive.lumps[2].payload(archive.data)==b'AB'
    assert archive.lumps[1].payload(archive.data)==b''


@pytest.mark.parametrize('raw',[b'',b'WAD2'+bytes(8), b'IWAD'+struct.pack('<ii',-1,12),
    b'IWAD'+struct.pack('<ii',1,12),b'PWAD'+struct.pack('<ii',0,-1)])
def test_invalid_directory(raw):
    with pytest.raises(ValueError):WadArchive.parse(raw)


def test_outside_lump_rejected():
    data=bytearray(wad([('A',b'ab')]))
    d=struct.unpack_from('<i',data,8)[0];struct.pack_into('<i',data,d,10000)
    with pytest.raises(ValueError):WadArchive.parse(bytes(data))


def test_full_export_reconstructs_every_source_byte(tmp_path):
    p=source(tmp_path);out=tmp_path/'export'
    r=extract_wad_media(p,out)
    m=manifest(out)
    assert r['decode_failure_count']==0 and r['all_primary_lumps_preserved']
    assert r['composed_textures']==1
    assert r['raw_lumps_extracted']==len(fixture_rows())
    rebuilt=bytearray(len(p.read_bytes()))
    for row in m['container_ranges']:
        content=(out/row['path']).read_bytes();rebuilt[row['offset']:row['offset']+len(content)]=content
    for row in m['members']:
        content=(out/row['raw']['path']).read_bytes()
        rebuilt[row['offset']:row['offset']+len(content)]=content
    assert bytes(rebuilt)==p.read_bytes()
    assert r['output_bytes']==sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
    for row in m['files']:
        assert sha256((out/row['path']).read_bytes()).hexdigest()==row['sha256']
    assert all((p.stat().st_mode & 0o777)==0o600 for p in out.rglob('*') if p.is_file())
    assert json.loads((out/'sprite-views.json').read_text())['frames'][0]['views']==[
        dict(frame='A',frame_index=0,rotation=2,mirrored=False),dict(frame='A',frame_index=0,rotation=8,mirrored=True)]


def test_duplicate_names_and_path_safety(tmp_path):
    p=source(tmp_path,[('../bad',b'x'),('../bad',b'y')])
    with pytest.raises(ValueError,match='ambiguous'):extract_wad_media(p,tmp_path/'fail',member='name:../bad')
    r=extract_wad_media(p,tmp_path/'out')
    assert r['raw_lumps_extracted']==2 and len(list((tmp_path/'out/raw').iterdir()))==2
    assert not (tmp_path/'bad').exists()
    r=extract_wad_media(p,tmp_path/'one',member='lump:1')
    assert not r['all_primary_lumps_preserved'] and r['selected_lumps']==1


def test_overlay_palette_pnames_and_last_patch_binding(tmp_path):
    base=source(tmp_path,[('PLAYPAL',palettes()),('PNAMES',pnames()),('PART',patch())])
    primary=tmp_path/'patch.wad';primary.write_bytes(wad([('TEXTURE1',textures()),('PART',patch()),('part',patch((((0,b'\x32'),),),height=1))]))
    r=extract_wad_media(primary,tmp_path/'out',base_wad=base)
    m=manifest(tmp_path/'out');t=m['textures'][0]
    assert t['dependencies'][0]['input_role']=='primary' and t['dependencies'][0]['index']==2
    assert t['pnames_source']['input_role']=='base' and r['decode_failure_count']==0
    indices=(tmp_path/'out'/t['outputs'][0]['path']).read_bytes()
    assert indices[0]==50


def test_missing_palette_not_invented(tmp_path):
    p=source(tmp_path,[('ART',patch())]);r=extract_wad_media(p,tmp_path/'out')
    assert r['missing_dependency_count']==1 and not list((tmp_path/'out').rglob('*.png'))
    assert len(list((tmp_path/'out').rglob('*.indices.bin')))==1


def test_missing_texture_patch_preserves_raw(tmp_path):
    p=source(tmp_path,[('PNAMES',pnames()),('TEXTURE1',textures())]);r=extract_wad_media(p,tmp_path/'out')
    assert r['decode_failure_count']==1 and r['all_primary_lumps_preserved']


def test_raw_mode_does_not_decode_bad_known_lump(tmp_path):
    p=source(tmp_path,[('S_START',b''),('BAD',b'bad'),('S_END',b'')])
    r=extract_wad_media(p,tmp_path/'raw',wad_mode='raw')
    assert r['decode_failure_count']==0
    r=extract_wad_media(p,tmp_path/'both')
    assert r['decode_failure_count']==1 and r['raw_lumps_extracted']==3


def test_deterministic_export(tmp_path):
    p=source(tmp_path)
    extract_wad_media(p,tmp_path/'a');extract_wad_media(p,tmp_path/'b')
    assert (tmp_path/'a/wad-manifest.json').read_bytes()==(tmp_path/'b/wad-manifest.json').read_bytes()


def test_limits_rollback_existing_and_unowned_destinations(tmp_path):
    p=source(tmp_path)
    with pytest.raises(ValueError,match='budget'):extract_wad_media(p,tmp_path/'out',max_output_bytes=10)
    assert not (tmp_path/'out').exists()
    (tmp_path/'out').mkdir();(tmp_path/'out/sentinel').write_text('keep')
    with pytest.raises(FileExistsError):extract_wad_media(p,tmp_path/'out')
    assert (tmp_path/'out/sentinel').read_text()=='keep'
    public = tmp_path / 'public'
    public.mkdir(mode=0o755)
    public.chmod(0o755)  # The test runner may have a private umask.
    with pytest.raises(ValueError,match='not_private'):extract_wad_media(p,public/'new')
    repo=tmp_path/'repo';repo.mkdir(mode=0o700);(repo/'.git').write_text('worktree')
    with pytest.raises(ValueError,match='inside_git'):extract_wad_media(p,repo/'new')


def test_symlinks_refused(tmp_path):
    p=source(tmp_path);link=tmp_path/'link.wad';link.symlink_to(p)
    with pytest.raises(ValueError):inspect_wad_media(link)
    parent=tmp_path/'linked';parent.symlink_to(tmp_path,target_is_directory=True)
    with pytest.raises(ValueError):extract_wad_media(p,parent/'new')


@pytest.mark.parametrize('kwargs',[{'palette':True},{'palette':256},{'palette':7},{'wad_mode':'guess'},
    {'max_output_bytes':True},{'max_output_bytes':0},{'member':'lump:999'}])
def test_bad_options(tmp_path,kwargs):
    p=source(tmp_path)
    with pytest.raises(ValueError):extract_wad_media(p,tmp_path/'out',**kwargs)
    assert not (tmp_path/'out').exists()


def test_pagination(tmp_path):
    p=source(tmp_path)
    a=inspect_wad_media(p,limit=2);b=inspect_wad_media(p,start=a['next_start'],limit=2)
    assert a['members'][0]['id']=='lump:0' and b['members'][0]['id']=='lump:2'
    for bad in ({'limit':0},{'start':-1},{'limit':True}):
        with pytest.raises(ValueError):inspect_wad_media(p,**bad)


def test_public_cli_json_capability_and_format_catalog(tmp_path,capsys):
    from fdisbull.cli import main,respond
    from fdisbull.media import media_modules
    p=source(tmp_path)
    assert 'doom-wad' in {m['name'] for m in media_modules()['modules']}
    assert main(['media-inspect',str(p),'--adapter','doom-wad','--limit','2'])==0
    assert json.loads(capsys.readouterr().out)['result']['lump_count']==len(fixture_rows())
    result=respond({'method':'media-extract','params':dict(path=str(p),output=str(tmp_path/'out'),adapter='doom-wad',member='all')})
    assert result['ok'],result
    assert result['result']['raw_lumps_extracted']==len(fixture_rows())
    assert main(['file-identify',str(p)])==0
    result=json.loads(capsys.readouterr().out)
    assert 'doom-wad' in json.dumps(result)


def test_foreign_parameters_refused(tmp_path):
    from fdisbull.media import inspect_media,extract_media
    p=source(tmp_path)
    for extras in ({'volume_root':'x'},{'index_path':'x'},{'number':0}):
        with pytest.raises(ValueError):inspect_media(p,adapter='doom-wad',**extras)
    with pytest.raises(ValueError):extract_media(p,tmp_path/'out',adapter='doom-wad',member='all',number=0)
    with pytest.raises(ValueError):inspect_media(p,adapter='mz-envelope',base_wad=p)


def map_rows():
    return [('MAP01',b''),('THINGS',struct.pack('<hhHHH',-1,2,90,3,7)),
            ('LINEDEFS',struct.pack('<7H',0,1,1,0,0,0,65535)),
            ('SIDEDEFS',struct.pack('<hh8s8s8sH',0,0,b'-',b'-',b'WALL',0)),
            ('VERTEXES',struct.pack('<4h',0,0,64,0)),('SEGS',struct.pack('<6H',0,1,0,0,0,0)),
            ('SSECTORS',struct.pack('<2H',1,0)),('NODES',b''),
            ('SECTORS',struct.pack('<hh8s8shHH',0,128,b'FLOOR',b'CEIL',160,0,0)),
            ('REJECT',b'\0'),('BLOCKMAP',bytes(8))]


def test_map_exports_original_coordinates_and_all_raw_tables(tmp_path):
    p=source(tmp_path,map_rows());r=extract_wad_media(p,tmp_path/'out')
    assert not r['decode_failure_count']
    m=manifest(tmp_path/'out');entry=m['members'][0]
    doc=json.loads((tmp_path/'out'/entry['outputs'][0]['path']).read_text())
    assert doc['source_sha256']==sha256(p.read_bytes()).hexdigest()
    assert doc['tables']['THINGS']['records'][0]==[-1,2,90,3,7]
    assert doc['tables']['THINGS']['source']['offset']==WadArchive.parse(p.read_bytes()).lumps[1].offset
    assert len(doc['tables'])==10


@pytest.mark.parametrize('rows',[map_rows()+[('BEHAVIOR',b'script')],
    [('MAP01',b''),('TEXTMAP',b'namespace="ZDoom";'),('ENDMAP',b'')]])
def test_extended_maps_not_misread_as_classic(tmp_path,rows):
    p=source(tmp_path,rows);r=extract_wad_media(p,tmp_path/'out')
    assert r['decode_failure_count']==1 and r['all_primary_lumps_preserved']
    assert 'unsupported map' in r['decode_failures'][0]['reason']


def test_decoded_mode_has_no_dangling_map_raw_path(tmp_path):
    p=source(tmp_path,map_rows());extract_wad_media(p,tmp_path/'out',wad_mode='decoded')
    entry=manifest(tmp_path/'out')['members'][0]
    doc=json.loads((tmp_path/'out'/entry['outputs'][0]['path']).read_text())
    assert not doc['tables']['THINGS']['raw_available'] and 'raw_path' not in doc['tables']['THINGS']


def test_sprite_frame_indices_beyond_z_and_mirroring(tmp_path):
    p=source(tmp_path,[('PLAYPAL',palettes()),('S_START',b''),('TEST[2]8',patch()),('S_END',b'')])
    extract_wad_media(p,tmp_path/'out')
    frame=json.loads((tmp_path/'out/sprite-views.json').read_text())['frames'][0]
    assert frame['views']==[dict(frame='[',frame_index=26,rotation=2,mirrored=False),
                            dict(frame=']',frame_index=28,rotation=8,mirrored=True)]


@pytest.mark.parametrize('limit_name,limit',[('MAX_FILES',2),('MAX_PIXELS',1)])
def test_global_file_and_pixel_limits_roll_back(tmp_path,monkeypatch,limit_name,limit):
    import fdisbull.wad_media as module
    p=source(tmp_path)
    monkeypatch.setattr(module,limit_name,limit)
    with pytest.raises(ValueError,match='budget'):extract_wad_media(p,tmp_path/'out')
    assert not (tmp_path/'out').exists()


@pytest.mark.parametrize('format_,count,division',[(0,2,70),(0,1,0),(1,1,0x8000),(1,1,0xe800)])
def test_invalid_midi_header_semantics(format_,count,division):
    data=b'MThd'+struct.pack('>IHHH',6,format_,count,division)+b'MTrk'+struct.pack('>I',4)+b'\0\xff\x2f\0'
    with pytest.raises(codec.WadDecodeError):codec.inspect_midi(data)
