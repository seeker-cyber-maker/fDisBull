"""Bounded headers for game archives, speech and video seen in GOG intakes.

Recognition only: declared sizes and tables are compared with the source. No
payload is decompressed, decoded, extracted or rewritten here.
"""
from __future__ import annotations

import struct

LE, BE = 'little', 'big'


def definitions(make, field, magic):
    rows = [
        ('quake-pack', 'Quake PACK archive', 'archive', [magic(0, b'PACK')],
         [field('directory_offset', 4, 'u32le', 'Member table'), field('directory_bytes', 8, 'u32le', '64 bytes per member')], LE,
         'Directory names and extents only; no member extraction.',
         'https://github.com/id-Software/Quake/blob/master/WinQuake/common.c'),
        ('doom-wad', 'Doom IWAD / PWAD', 'archive', [magic(0, b'IWAD'), magic(0, b'PWAD')],
         [field('lumps', 4, 'i32le', 'Directory entries'), field('directory_offset', 8, 'i32le', '16 bytes per lump')], LE,
         'Directory extents only; use the doom-wad module for lumps up to its own source limit.',
         'https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/w_wad.h'),
        ('ogg', 'Ogg stream', 'audio', [magic(0, b'OggS\0')],
         [field('flags', 5, 'u8', 'Bit 1 marks a first page'), field('segments', 26, 'u8', 'Lacing table length')], LE,
         'First page only; no CRC, later pages or codec decode.', 'https://www.rfc-editor.org/rfc/rfc3533'),
        ('sierra-vmd', 'Sierra / Coktel VMD', 'video', [magic(0, b'\x2e\x03')],
         [field('frames', 6, 'u16le', 'Frame count'), field('width', 12, 'u16le', 'Width'), field('height', 14, 'u16le', 'Height'),
          field('index_offset', 812, 'u32le', 'Six bytes per frame, then frame records')], LE,
         'Compound header and index extent only; no video/audio decode or framing writer.',
         'https://github.com/FFmpeg/FFmpeg/blob/master/libavformat/sierravmd.c'),
        ('sierra-sol', 'Sierra SOL audio', 'audio', [magic(2, b'SOL\0')],
         [field('header_bytes', 1, 'u8', 'Excludes the first two bytes'), field('rate', 6, 'u16le', 'Sample rate'),
          field('flags', 8, 'u8', 'Compression, width, sign and channel bits'), field('audio_bytes', 9, 'u32le', 'Payload length')], LE,
         'First record only. RESOURCE.AUD and RESOURCE.SFX join many records and need their maps; no DPCM decode.',
         'https://github.com/scummvm/scummvm/blob/master/engines/sci/sound/decoders/sol.cpp'),
        ('sierra-robot', 'Sierra Robot animation', 'animation', [magic(0, b'\x16\x00SOL\0')],
         [field('version', 6, 'u16le', '4, 5 or 6'), field('frames', 14, 'u16le', 'Frame count'), field('palette_bytes', 16, 'u16le', 'Palette block')], LE,
         'Fixed header only; no cel, audio or cue decode.',
         'https://github.com/scummvm/scummvm/blob/master/engines/sci/video/robot_decoder.h'),
        ('scumm-sou', 'SCUMM MONSTER.SOU speech', 'audio', [magic(0, b'SOU \0\0\0\0')],
         [field('first_tag', 8, 'fourcc', 'VCTL lip-sync block, followed by a VOC file')], BE,
         'First tag only. Entries are addressed by script offsets, so the file has no directory. CDDA.SOU is a different format.',
         'https://github.com/scummvm/scummvm/blob/master/engines/scumm/sound.cpp'),
        ('fmod-fsb5', 'FMOD FSB5 sample bank', 'audio', [magic(0, b'FSB5')],
         [field('samples', 8, 'u32le', 'Sample count'), field('sample_headers', 12, 'u32le', 'Bytes'), field('names', 16, 'u32le', 'Bytes'),
          field('data', 20, 'u32le', 'Bytes'), field('codec', 24, 'u32le', 'Bank codec')], LE,
         'First bank extent only; later joined banks and samples are not decoded.', 'https://github.com/HearthSim/python-fsb5'),
        ('rnc', 'Rob Northen Compression', 'compression', [magic(0, b'RNC\x01'), magic(0, b'RNC\x02')],
         [field('unpacked_bytes', 4, 'u32be', 'Decoded length'), field('packed_bytes', 8, 'u32be', 'Length after the 18-byte header'),
          field('crcs', 12, 'u16be[2]', 'Decoded and packed CRC-16')], BE,
         'Declared lengths only; CRCs are not checked and data is not decompressed. The contained format stays unknown.',
         'https://github.com/lab313ru/rnc_propack_source'),
        ('ms-szdd', 'Microsoft SZDD compressed file', 'compression', [magic(0, b'SZDD\x88\xf0\x27\x33')],
         [field('unpacked_bytes', 10, 'u32le', 'Decoded length')], LE, 'Header only; not decompressed.',
         'https://www.cabextract.org.uk/libmspack/doc/szdd_kwaj_format.html'),
        ('ms-kwaj', 'Microsoft KWAJ compressed file', 'compression', [magic(0, b'KWAJ\x88\xf0\x27\xd1')],
         [field('method', 8, 'u16le', '0..4'), field('data_offset', 10, 'u16le', 'Compressed data')], LE, 'Header only; not decompressed.',
         'https://www.cabextract.org.uk/libmspack/doc/szdd_kwaj_format.html'),
        ('blue-byte-tpwm', 'Blue Byte TPWM packed file', 'compression', [magic(0, b'TPWM')], [], LE,
         'Signature only: the following fields are not recovered, so nothing about the content is claimed.',
         'Observed in 619 files of an owned Battle Isle installation'),
    ]
    return [make(i, n, c, s, f, endian=e, limitations=[l], provenance=[p]) for i, n, c, s, f, e, l, p in rows]


def probe(prefix, reader):
    from .format_registry import MAX_TABLE_BYTES, _result
    size = reader.size

    def result(ident, name, category, valid, warning, **metadata):
        return _result(ident, name, category, valid=bool(valid), metadata=metadata, warnings=[warning])

    if prefix[:4] == b'PACK':
        if len(prefix) < 12:
            return result('quake-pack', 'Quake PACK', 'archive', False, 'Truncated header')
        offset, amount = struct.unpack_from('<2I', prefix, 4)
        valid = offset >= 12 and amount % 64 == 0 and offset + amount <= size
        checked = min(amount, MAX_TABLE_BYTES) // 64 if valid else 0
        table = reader.read(offset, checked * 64)
        for at in range(0, len(table), 64):
            start, length = struct.unpack_from('<2I', table, at + 56)
            valid = valid and table[at] != 0 and start + length <= size
        return result('quake-pack', 'Quake PACK', 'archive', valid, 'Members are not extracted or decoded',
                      members=amount // 64, directory_offset=offset, members_checked=checked)
    if prefix[:4] in (b'IWAD', b'PWAD'):
        if len(prefix) < 12:
            return result('doom-wad', 'Doom WAD', 'archive', False, 'Truncated header')
        count, offset = struct.unpack_from('<2i', prefix, 4)
        valid = count >= 0 and offset >= 12 and offset + 16 * count <= size
        checked = min(count, MAX_TABLE_BYTES // 16) if valid else 0
        for start, length, _ in struct.iter_unpack('<2i8s', reader.read(offset, 16 * checked) if checked else b''):
            # Empty markers may carry any offset.
            valid = valid and length >= 0 and (length == 0 or 0 <= start <= size - length)
        return result('doom-wad', 'Doom WAD', 'archive', valid, 'Lumps are not decoded', kind=prefix[:4].decode(),
                      lumps=count, directory_offset=offset, lumps_checked=checked)
    if prefix[:5] == b'OggS\0':
        count = prefix[26] if len(prefix) > 26 else 0
        start = 27 + count
        valid = count > 0 and len(prefix) >= start and prefix[5] & 2 and start + sum(prefix[27:start]) <= size
        packet = prefix[start:start + 8]
        codec = ('vorbis' if packet[:7] == b'\x01vorbis' else 'opus' if packet == b'OpusHead' else
                 'flac' if packet[:5] == b'\x7fFLAC' else 'theora' if packet[:7] == b'\x80theora' else 'unknown')
        return result('ogg', 'Ogg stream', 'audio', valid, 'First page only', first_codec=codec)
    if prefix[:2] == b'\x2e\x03' and len(prefix) >= 816:
        # Two bytes are weak evidence, so claim nothing unless every field agrees.
        frames, = struct.unpack_from('<H', prefix, 6)
        width, height = struct.unpack_from('<2H', prefix, 12)
        index, = struct.unpack_from('<I', prefix, 812)
        if frames and 0 < width <= 2048 and 0 < height <= 2048 and 816 <= index and index + 6 * frames <= size:
            return result('sierra-vmd', 'Sierra / Coktel VMD', 'video', True, 'Frames and audio are not decoded',
                          frames=frames, width=width, height=height, index_offset=index)
    if prefix[:6] == b'\x16\x00SOL\0':
        valid = len(prefix) >= 60
        meta = {}
        if valid:
            version, = struct.unpack_from('<H', prefix, 6)
            frames, palette = struct.unpack_from('<2H', prefix, 14)
            valid = 4 <= version <= 6 and frames > 0 and palette < size
            meta = dict(version=version, frames=frames, palette_bytes=palette)
        return result('sierra-robot', 'Sierra Robot', 'animation', valid, 'Cels and audio are not decoded', **meta)
    if prefix[2:6] == b'SOL\0' and prefix[0] in (0x0d, 0x8d):
        valid = len(prefix) >= 13 and prefix[1] in (0x0b, 0x0c)
        meta = {}
        if valid:
            rate, flags, amount = struct.unpack_from('<HBI', prefix, 6)
            end = 2 + prefix[1] + amount
            valid = 4000 <= rate <= 48000 and end <= size
            meta = dict(rate=rate, flags=flags, first_record_bytes=amount, trailing_bytes=max(0, size - end))
        return result('sierra-sol', 'Sierra SOL audio', 'audio', valid, 'First record only; no DPCM decode', **meta)
    if prefix[:8] == b'SOU \0\0\0\0':
        return result('scumm-sou', 'SCUMM speech', 'audio', prefix[8:12] in (b'VCTL', b'VTTL'), 'No directory; entries need script offsets')
    if prefix[:4] == b'FSB5':
        valid = len(prefix) >= 60
        meta = {}
        if valid:
            version, samples, headers, names, data, codec = struct.unpack_from('<6I', prefix, 4)
            end = (60 if version else 64) + headers + names + data
            valid = version <= 1 and samples > 0 and end <= size
            meta = dict(samples=samples, codec=codec, first_bank_bytes=end, trailing_bytes=max(0, size - end))
        return result('fmod-fsb5', 'FMOD FSB5', 'audio', valid, 'First bank only; samples are not decoded', **meta)
    if prefix[:4] in (b'RNC\x01', b'RNC\x02'):
        valid = len(prefix) >= 18
        meta = {}
        if valid:
            unpacked, packed = struct.unpack_from('>2I', prefix, 4)
            valid = unpacked > 0 and packed > 0 and 18 + packed <= size
            meta = dict(method=prefix[3], unpacked_bytes=unpacked, packed_bytes=packed, trailing_bytes=max(0, size - 18 - packed))
        return result('rnc', 'Rob Northen Compression', 'compression', valid, 'Contained format unknown until decompressed', **meta)
    if prefix[:8] == b'SZDD\x88\xf0\x27\x33':
        return result('ms-szdd', 'Microsoft SZDD', 'compression', len(prefix) > 14 and prefix[8] == 0x41, 'Not decompressed')
    if prefix[:8] == b'KWAJ\x88\xf0\x27\xd1':
        valid = len(prefix) >= 14
        if valid:
            method, offset = struct.unpack_from('<2H', prefix, 8)
            valid = method <= 4 and 14 <= offset <= size
        return result('ms-kwaj', 'Microsoft KWAJ', 'compression', valid, 'Not decompressed')
    if prefix[:4] == b'TPWM' and size > 8:
        return result('blue-byte-tpwm', 'Blue Byte TPWM', 'compression', True, 'Signature only; no field is interpreted')
    return None
