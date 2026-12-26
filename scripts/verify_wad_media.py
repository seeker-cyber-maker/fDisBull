"""Independent readback for a private classic WAD media export.

This script imports no fDisBull decoder. It compares source bytes against raw
exports; reconstructs patch columns and texture layers with NumPy; and reads
WAV/PNG/MIDI through separate libraries. It is not the original game renderer,
DMX engine or a test of physical audio. Requires numpy, Pillow and mido.
"""
from __future__ import annotations
import argparse
from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import time
import wave

import mido
import numpy as np
from PIL import Image


class VerificationError(RuntimeError):
    pass


def require(condition, detail):
    if not condition:
        raise VerificationError(detail)


def directory(data):
    require(len(data) >= 12 and data[:4] in (b'IWAD', b'PWAD'), 'invalid WAD header')
    n, at = struct.unpack_from('<ii', data, 4)
    require(0 <= n <= 20_000 and 12 <= at <= len(data) - n * 16,
            'invalid WAD directory extent')
    return [(pos, size, name.rstrip(b'\0')) for pos, size, name in
            struct.iter_unpack('<ii8s', data[at:at+n*16])]


def patch_array(data):
    w, h, left, top = struct.unpack_from('<HHhh', data)
    pixels = np.zeros((h, w), dtype=np.uint8)
    opacity = pixels.copy()
    # Decode source posts directly into strided columns. No production helpers.
    for x, start in enumerate(struct.unpack_from('<'+'I'*w, data, 8)):
        stream = io.BytesIO(data)
        stream.seek(start)
        while True:
            row = stream.read(1)[0]
            if row == 255:
                break
            length = stream.read(1)[0]
            stream.read(1)
            pixels[row:row+length, x] = np.frombuffer(stream.read(length), dtype=np.uint8)
            opacity[row:row+length, x] = 255
            stream.read(1)
    return pixels, opacity, left, top


def midi_source_events(data):
    """Separate MUS byte walk emits normalized tuples for the MIDI file reader."""
    score_length, score_start = struct.unpack_from('<HH', data, 4)
    stream = io.BytesIO(data[score_start:score_start+score_length])
    velocities = dict.fromkeys(range(16), 127)
    tick = 0
    events = []
    controls = [0,32,1,7,10,11,91,93,64,67,120,123,126,127,121]
    def byte():
        return stream.read(1)[0]
    while True:
        b = byte()
        event, original = (b & 0x70) >> 4, b & 15
        channel = 9 if original == 15 else original + (original >= 9)
        if event == 6:
            events.append(('end_of_track',tick))
            return events
        if event == 0:
            events.append(('note_off',tick,channel,byte() & 127,0))
        elif event == 1:
            n = byte()
            if n >= 128:
                velocities[original] = byte() & 127
            events.append(('note_on',tick,channel,n & 127,velocities[original]))
        elif event == 2:
            events.append(('pitchwheel',tick,channel,byte()*64-8192))
        elif event == 3:
            events.append(('control_change',tick,channel,controls[byte()],0))
        elif event == 4:
            kind, val = byte(), byte()
            if kind:
                events.append(('control_change',tick,channel,controls[kind],min(127,val)))
            else:
                events.append(('program_change',tick,channel,val & 127))
        else:
            raise ValueError('Unexpected event in corpus verifier')
        if b & 128:
            delay = 0
            while True:
                nxt = byte()
                delay = delay*128 + (nxt & 127)
                if not nxt & 128:
                    break
            tick += delay


def verify(source: Path, root: Path) -> dict:
    started = time.perf_counter()
    data = source.read_bytes()
    document = json.loads((root/'wad-manifest.json').read_text())
    require(document['source']['sha256'] == sha256(data).hexdigest(), 'source sha256 does not match manifest')
    require(document['all_primary_lumps_preserved'] and document['mode'] == 'both', 'manifest does not preserve all primary lumps in both mode')
    require(not document['decode_failures'] and not document['missing_dependencies'], 'manifest records decode failures or missing dependencies')
    rows = directory(data)
    members = document['members']
    require(isinstance(members, list) and len(members) == len(rows)
            and document['lump_count'] == document['raw_lumps_extracted'] == len(rows),
            'incomplete WAD occurrence list')
    raw_paths = set()
    directory_offset = struct.unpack_from('<i', data, 8)[0]
    lookup = {name.upper(): i for i,(_,_,name) in enumerate(rows)}
    count = Counter()
    for item in document['files']:
        blob = (root/item['path']).read_bytes()
        require(len(blob) == item['size'] and sha256(blob).hexdigest() == item['sha256'], item['path'])
        count['hashed_outputs'] += 1
    # Preserve overlaps, directory order and bytes not referenced by any lump.
    rebuilt = bytearray(len(data))
    covered = bytearray(len(data))
    for part in document['container_ranges']:
        blob = (root/part['path']).read_bytes()
        start = part['offset']
        require(type(start) is int and 0 <= start <= len(data) - len(blob)
                and part['size'] == len(blob), 'invalid container range')
        require(data[start:start+len(blob)] == blob, 'Independent WAD check failed: data[start:start+len(blob)] == blob')
        rebuilt[start:start+len(blob)] = blob
        covered[start:start+len(blob)] = b'\1'*len(blob)
    def payload(index):
        start, size, _ = rows[index]
        return data[start:start+size]
    palette = np.frombuffer(payload(lookup[b'PLAYPAL']),dtype=np.uint8).reshape(-1,256,3)
    def outputs(entry):
        return {Path(o['path']).suffix: root/o['path'] for o in entry['outputs']}
    def compare_image(entry,pixels,mask):
        index_path = next(root/x['path'] for x in entry['outputs'] if x['path'].endswith('.indices.bin'))
        mask_path = next(root/x['path'] for x in entry['outputs'] if x['path'].endswith('.opacity.bin'))
        png_path = next(root/x['path'] for x in entry['outputs'] if x['path'].endswith('.png'))
        require(index_path.read_bytes() == pixels.tobytes(), str(index_path))
        require(mask_path.read_bytes() == mask.tobytes(), str(mask_path))
        rgba = np.concatenate((palette[document['palette_index']][pixels], mask[...,None]),axis=2)
        with Image.open(png_path) as image:
            require(np.array_equal(np.asarray(image.convert('RGBA')),rgba),str(png_path))
        count['verified_rasters'] += 1
        count['verified_pixels'] += pixels.size
    for index, (item, row) in enumerate(zip(members, rows, strict=True)):
        start, size, name = row
        require(type(item['index']) is int and item['index'] == index
                and item['id'] == f'lump:{index}', 'unexpected WAD occurrence index')
        require(type(item['offset']) is int and type(item['size']) is int
                and (item['offset'], item['size']) == (start, size)
                and 0 <= start <= len(data) and 0 <= size <= len(data) - start,
                'invalid WAD occurrence extent')
        name_at = directory_offset + index * 16 + 8
        require(bytes.fromhex(item['name_bytes_hex']) == data[name_at:name_at + 8],
                'WAD occurrence name mismatch')
        raw = item['raw']
        raw_path = raw['path']
        require(raw_path not in raw_paths and Path(raw_path).parent == Path('raw')
                and Path(raw_path).name.startswith(f'{index:06d}_'), 'unexpected raw occurrence path')
        raw_paths.add(raw_path)
        blob = (root / raw_path).read_bytes()
        require(len(blob) == raw['size'] == size and blob == payload(index)
                and sha256(blob).hexdigest() == raw['sha256'] == item['sha256'],
                'raw occurrence readback mismatch')
        rebuilt[start:start + size] = blob
        covered[start:start + size] = b'\1' * size
        count['raw_lumps'] += 1
        if item['kind'] == 'patch':
            pixels,mask,left,top = patch_array(blob)
            compare_image(item,pixels,mask)
            require((left,top) == (item['image']['left'],item['image']['top']), item['image'])
            count['patch_images'] += 1
        elif item['kind'] == 'flat':
            pixels = np.frombuffer(blob,dtype=np.uint8).reshape(64,64)
            compare_image(item,pixels,np.full_like(pixels,255))
            count['flats'] += 1
        elif item['kind'] == 'dmx-pcm':
            _,rate,n = struct.unpack_from('<HHI',blob)
            for out in item['outputs']:
                with wave.open(str(root/out['path']),'rb') as audio:
                    expected = blob[8:8+n]
                    if out['path'].endswith('.dmx-playback.wav'):
                        expected = expected[16:-16]
                    require((audio.getnchannels(),audio.getsampwidth(),audio.getframerate()) == (1,1,rate), 'Independent WAD check failed: (audio.getnchannels(),audio.getsampwidth(),audio.getframerate()) == (1,1,rate)')
                    require(audio.readframes(audio.getnframes()) == expected, 'Independent WAD check failed: audio.readframes(audio.getnframes()) == expected')
                    count['wav_files'] += 1
            count['pcm_lumps'] += 1
        elif item['kind'] == 'mus':
            mfile = mido.MidiFile(str(outputs(item)['.mid']))
            require(mfile.type == 0 and mfile.ticks_per_beat == 70, 'Independent WAD check failed: mfile.type == 0 and mfile.ticks_per_beat == 70')
            events,absolute = [],0
            for msg in mfile.tracks[0]:
                absolute += msg.time
                if msg.type == 'set_tempo':
                    require(msg.tempo == 500000 and absolute == 0, 'Independent WAD check failed: msg.tempo == 500000 and absolute == 0')
                    continue
                fields = {'note_on':('channel','note','velocity'),'note_off':('channel','note','velocity'),
                          'program_change':('channel','program'),'control_change':('channel','control','value'),
                          'pitchwheel':('channel','pitch'),'end_of_track':()}
                events.append((msg.type,absolute,*(getattr(msg,x) for x in fields[msg.type])))
            require(events == midi_source_events(blob), item['id'])
            count['mus_files'] += 1
            count['midi_events'] += len(events)
        elif item['kind'] == 'pc-speaker':
            doc = json.loads(outputs(item)['.json'].read_text())
            n = int.from_bytes(blob[2:4],'little')
            require(doc['codes'] == list(blob[4:4+n]), "Independent WAD check failed: doc['codes'] == list(blob[4:4+n])")
            count['pc_sequences'] += 1
        elif item['kind'] == 'map-marker':
            doc = json.loads(outputs(item)['.json'].read_text())
            require(not doc['reference_issues'] and len(doc['tables']) == 10, "Independent WAD check failed: not doc['reference_issues'] and len(doc['tables']) == 10")
            for table in doc['tables'].values():
                a,b = table['source']['offset'],table['source']['size']
                require((root/table['raw_path']).read_bytes() == data[a:a+b], "Independent WAD check failed: (root/table['raw_path']).read_bytes() == data[a:a+b]")
            count['maps'] += 1
    # Independently parse texture directories, then vector-composite source patches.
    cache={}
    for table_id in (b'TEXTURE1',b'TEXTURE2'):
        if table_id not in lookup:
            continue
        table = payload(lookup[table_id])
        n = int.from_bytes(table[:4],'little',signed=True)
        names = payload(lookup[b'PNAMES'])
        for index in range(n):
            at = int.from_bytes(table[4+index*4:8+index*4],'little',signed=True)
            name,_,w,h,_,npats = struct.unpack_from('<8sIhhIh',table,at)
            canvas=np.zeros((h,w),dtype=np.uint8);alpha=canvas.copy()
            for p in range(npats):
                x,y,ref,_,_ = struct.unpack_from('<hhhhh',table,at+22+10*p)
                patch_name=names[4+8*ref:12+8*ref].rstrip(b'\0').upper()
                key=lookup[patch_name]
                if key not in cache:
                    cache[key] = patch_array(payload(key))
                raster,mask,_,_=cache[key]
                ph,pw=raster.shape
                dx0,dy0=max(0,x),max(0,y);dx1,dy1=min(w,x+pw),min(h,y+ph)
                if dx0>=dx1 or dy0>=dy1:
                    continue
                section=raster[dy0-y:dy1-y,dx0-x:dx1-x]
                allowed=mask[dy0-y:dy1-y,dx0-x:dx1-x] != 0
                view=canvas[dy0:dy1,dx0:dx1];aview=alpha[dy0:dy1,dx0:dx1]
                view[allowed]=section[allowed];aview[allowed]=255
            entry=next(e for e in document['textures'] if e['source']==f'lump:{lookup[table_id]}' and e['index']==index)
            require(entry['name'].encode()==name.rstrip(b'\0'), entry['name'])
            compare_image(entry,canvas,alpha)
            count['textures']+=1
    require(0 not in covered and bytes(rebuilt)==data, 'exported bytes do not reconstruct the source container')
    views=json.loads((root/'sprite-views.json').read_text())['frames']
    expected={x['id'] for x in document['members'] if x.get('namespace')=='sprites' and x['kind']=='patch'}
    require({x['lump'] for x in views}==expected, 'sprite view metadata does not match exported sprite patches')
    count['sprite_lumps_with_view_metadata']=len(views)
    return dict(source_sha256=sha256(data).hexdigest(),counts=dict(sorted(count.items())),
                reconstructed_source_byte_identical=True,elapsed_seconds=time.perf_counter()-started,
                verification='separate source-byte/Pillow/NumPy/wave/mido readback, not original-engine rendering/audio')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--extracted',type=Path,required=True)
    parser.add_argument('--receipt',type=Path,required=True)
    args=parser.parse_args()
    result=verify(args.source,args.extracted)
    with args.receipt.open('x') as out:
        json.dump(result,out,sort_keys=True,indent=2)
        out.write('\n')
    print(json.dumps(result,sort_keys=True))


if __name__=='__main__':
    main()
