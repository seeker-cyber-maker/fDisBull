"""Projectless RTLink JSON compatibility for the !106 source delivery.

Use the current bounded RTLink reader for structural validation. Retain the
historical response fields, per-region export and overlay-relative decoder.
See docs/DOS_FORMATS_AND_RTLINK.md for provenance and limits.
"""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from contextlib import suppress
import stat
import struct

from .rtlink import MAX_OVERLAYS, MAX_SOURCE, _read, inspect_bytes


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _bounded(value, name, minimum, maximum):
    _require(type(value) is int and minimum <= value <= maximum,
             f'{name} must be an integer in {minimum}..{maximum}')
    return value


def _words(data, offset, count):
    _require(0 <= offset <= len(data) and 2 * count <= len(data) - offset,
             'Truncated structure or out-of-range file offset')
    return struct.unpack_from('<' + 'H' * count, data, offset)


def mz_header(data):
    """Validate a DOS load image, without guessing COM or following false e_lfanew."""
    _require(isinstance(data, bytes) and 28 <= len(data) <= MAX_SOURCE,
             'Expected 28 bytes to 64 MiB of DOS file data')
    _require(data[:2] in (b'MZ', b'ZM'), 'Not a DOS MZ header at file offset zero')
    h = _words(data, 0, 14)
    _, last, pages, relocations, paragraphs, minimum, maximum, ss, sp, checksum, ip, cs, table, overlay = h
    _require(pages > 0 and last < 512, 'Invalid MZ page count or last-page length')
    extent = pages * 512 if last == 0 else (pages - 1) * 512 + last
    header_bytes = paragraphs * 16
    _require(28 <= header_bytes <= extent <= len(data), 'MZ header/load extent outside file')
    if relocations:
        _require(28 <= table and table + 4 * relocations <= header_bytes,
                 'MZ relocation table outside declared header')
    image_size = extent - header_bytes
    entries = []
    for i in range(relocations):
        offset, segment = _words(data, table + 4 * i, 2)
        site = segment * 16 + offset
        _require(site + 2 <= image_size, 'MZ relocation word outside loaded image')
        entries.append({'offset': offset, 'segment': segment,
                        'image_offset': site, 'file_offset': header_bytes + site})
    entry = cs * 16 + ip
    _require(entry < image_size, 'MZ initial CS:IP is outside the file-backed image')
    # A DOS 0x1e relocation table can own 0x3c. Those bytes are not e_lfanew.
    pointer_free = (header_bytes >= 64 and
                    not (relocations and table < 64 and table + relocations * 4 > 60))
    secondary = None
    if pointer_free:
        target = struct.unpack_from('<I', data, 60)[0]
        if header_bytes <= target < len(data) - 1:
            signature = data[target:target + 4]
            family = ('PE' if signature == b'PE\0\0' else
                      signature[:2].decode('ascii') if signature[:2] in (b'NE', b'LE', b'LX') else None)
            if family:
                secondary = {'format': family, 'file_offset': target,
                             'status': 'signature_candidate; use the full format validator'}
    return {'format': 'DOS MZ', 'header_bytes': header_bytes,
            'declared_file_bytes': extent, 'loaded_image_bytes': image_size,
            'appended_bytes': len(data) - extent, 'relocation_count': relocations,
            'relocation_table_offset': table, 'relocations': entries,
            'entry_cs': cs, 'entry_ip': ip, 'entry_file_offset': header_bytes + entry,
            'initial_ss': ss, 'initial_sp': sp, 'minimum_extra_paragraphs': minimum,
            'maximum_extra_paragraphs': maximum, 'overlay_number': overlay,
            'secondary_header_pointer_available': pointer_free,
            'secondary_header': secondary, 'runtime_verified': False}


def inspect_rtlink_bytes(data):
    current = inspect_bytes(data)
    mz = mz_header(data)
    _require(mz['secondary_header'] is None, 'Extended executable needs a separate loader')
    _require(not any(r['unbacked_declared_bytes'] for r in current['overlays'][:-1]),
             'Only the final indexed overlay may have a partial paragraph')
    overlays = []
    for row in current['overlays']:
        relocations = [
            {'offset': item['offset'], 'segment': item['segment'],
             'code_offset': item['payload_offset'], 'file_offset': item['file_offset']}
            for item in row['relocations']
        ]
        overlays.append({
            'overlay_id': row['id'],
            'index_file_offset': row['table_record_offset'],
            'index_sha256': sha256(data[row['table_record_offset']:row['table_record_offset'] + 32]).hexdigest(),
            'load_segment_field': row['descriptor_load_paragraph'],
            'block_file_offset': row['header_offset'],
            'header_bytes': row['header_size'],
            'declared_block_end': row['header_offset'] + row['header_size'] + row['declared_payload_size'],
            'code_file_offset': row['file_offset'],
            'declared_code_bytes': row['declared_payload_size'],
            'available_code_bytes': row['size'],
            'unavailable_terminal_bytes': row['unbacked_declared_bytes'],
            'code_sha256': row['sha256'],
            'relocation_count': len(relocations),
            'relocations': relocations,
            'mapping': 'overlay-relative; runtime segment/generation not observed',
            'entrypoints': [],
            'code_data_boundaries': 'unknown',
        })
    repeated = {str(segment): count for segment, count in
                Counter(row['load_segment_field'] for row in overlays).items() if count > 1}
    return {
        'format': 'fdisbull-rtlink-1',
        'profile': 'rtlink-plus-embedded-v2',
        'source_sha256': current['source']['sha256'],
        'source_bytes': current['source']['size'],
        'marker_file_offset': current['signature_offset'],
        'mz': mz,
        'index_file_offset': current['table_offset'],
        'overlay_count': current['overlay_count'],
        'overlays': overlays,
        'total_relocations': current['relocation_count'],
        'available_overlay_bytes': sum(row['available_code_bytes'] for row in overlays),
        'unavailable_terminal_bytes': current['unbacked_declared_bytes'],
        'reused_load_segment_fields': repeated,
        'residual_ranges': [{'file_offset': item['offset'], 'bytes': item['size']}
                            for item in current['opaque_file_ranges']],
        'original_executed': False,
        'runtime_mapping_verified': False,
        'flattened_executable_produced': False,
        'limitations': [
            'Only embedded v2 is admitted; other RTLink layouts and external OVL files refuse.',
            'Overlay payloads can mix code and data; no entrypoint or reachability inferred.',
            'Load-segment fields are not observed live addresses. Overlays may share them.',
            'Unavailable terminal bytes remain unknown, not repaired or zero-filled.',
        ],
    }


def inspect_rtlink(path):
    return inspect_rtlink_bytes(_read(path))


def extract_rtlink(path, output, *, expected_sha256=None):
    """Export private, separate byte-exact regions; no relinking or execution."""
    data = _read(path)
    report = inspect_rtlink_bytes(data)
    if expected_sha256 is not None:
        _require(expected_sha256 == report['source_sha256'], 'Source identity differs from expected SHA-256')
    from .output_artifacts import _private_directory
    destination = Path(os.path.abspath(os.path.expanduser(os.fspath(output))))
    _require(destination.parent.is_dir(), 'Output parent must exist')
    _require(not destination.exists() and not destination.is_symlink(), 'Output already exists')
    _private_directory(destination.parent)
    _require(all(fn in os.supports_dir_fd for fn in (os.open, os.stat, os.unlink))
             and hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NOFOLLOW'),
             'Private extraction requires directory-relative file operations')
    destination.mkdir(mode=0o700)
    owned = destination.lstat()
    created = {}
    files = []
    dir_fd = -1
    try:
        _private_directory(destination)
        dir_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        _require(os.path.samestat(os.fstat(dir_fd), owned), 'Output directory changed during extraction')

        def require_current():
            try:
                current = os.stat(destination, follow_symlinks=False)
            except OSError:
                current = None
            _require(current is not None and os.path.samestat(current, owned)
                     and stat.S_IMODE(current.st_mode) & 0o077 == 0,
                     'Output directory changed during extraction')

        def unchanged(name, record):
            identity, expected = record

            def matches(current):
                return (os.path.samestat(current, identity)
                        and current.st_size == identity.st_size == len(expected)
                        and current.st_mtime_ns == identity.st_mtime_ns
                        and current.st_ctime_ns == identity.st_ctime_ns
                        and current.st_nlink == identity.st_nlink == 1)

            # A same-size edit can share both timestamps with the write.
            # Compare bounded chunks with the source before accepting or
            # removing an entry. Recheck the opened file and the name.
            try:
                if not matches(os.stat(name, dir_fd=dir_fd, follow_symlinks=False)):
                    return False
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
                with os.fdopen(fd, 'rb') as stream:
                    if not matches(os.fstat(fd)):
                        return False
                    for start in range(0, len(expected), 65536):
                        block = expected[start:start + 65536]
                        if stream.read(len(block)) != block:
                            return False
                    if stream.read(1) or not matches(os.fstat(fd)):
                        return False
                return matches(os.stat(name, dir_fd=dir_fd, follow_symlinks=False))
            except OSError:
                return False

        def require_entries():
            for name, record in created.items():
                _require(unchanged(name, record), 'Output file changed during extraction')

        regions = [('root-image.raw', report['mz']['header_bytes'], report['mz']['loaded_image_bytes'])]
        regions += [(f"overlay-{row['overlay_id']:04d}.raw", row['code_file_offset'], row['available_code_bytes'])
                    for row in report['overlays']]
        for name, offset, size in regions:
            payload = data[offset:offset + size]
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=dir_fd)
            with os.fdopen(fd, 'wb') as stream:
                created[name] = os.fstat(stream.fileno()), b''
                os.fchmod(stream.fileno(), 0o600)
                stream.write(payload)
                stream.flush()
                created[name] = os.fstat(stream.fileno()), memoryview(data)[offset:offset + size]
            files.append({'path': name, 'source_offset': offset, 'bytes': size,
                          'sha256': sha256(payload).hexdigest(), 'relocations_applied': False})
        _require(sha256(_read(path)).hexdigest() == report['source_sha256'], 'Source changed during extraction')
        require_current()
        require_entries()
        manifest = {**report, 'files': files, 'private_game_derived_data': True}
        fd = os.open('rtlink-manifest.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=dir_fd)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            created['rtlink-manifest.json'] = os.fstat(stream.fileno()), b''
            os.fchmod(stream.fileno(), 0o600)
            json.dump(manifest, stream, indent=2)
            stream.write('\n')
            stream.flush()
            expected = (json.dumps(manifest, indent=2) + '\n').encode('utf-8')
            created['rtlink-manifest.json'] = os.fstat(stream.fileno()), expected
        require_entries()
        require_current()
        return manifest
    except BaseException:
        # Cleanup is best effort. Never mask the original error or remove a
        # replacement directory, changed entry or unrelated file.
        if dir_fd != -1:
            for name, record in created.items():
                with suppress(OSError):
                    if unchanged(name, record):
                        os.unlink(name, dir_fd=dir_fd)
        with suppress(OSError):
            current = destination.lstat()
            if stat.S_ISDIR(current.st_mode) and os.path.samestat(current, owned):
                destination.rmdir()
        raise
    finally:
        if dir_fd != -1:
            with suppress(OSError):
                os.close(dir_fd)


def disassemble_rtlink(path, overlay_id, *, offset=0, max_instructions=64, max_bytes=4096):
    """Linear candidate disassembly of one identified, unrelocated overlay."""
    from iced_x86 import Decoder, Formatter, FormatterSyntax, Code
    _bounded(overlay_id, 'overlay_id', 2, MAX_OVERLAYS + 1)
    _bounded(offset, 'offset', 0, MAX_SOURCE)
    _bounded(max_instructions, 'max_instructions', 1, 4096)
    _bounded(max_bytes, 'max_bytes', 1, 65536)
    data = _read(path)
    report = inspect_rtlink_bytes(data)
    row = next((r for r in report['overlays'] if r['overlay_id'] == overlay_id), None)
    _require(row is not None, 'Overlay ID not in this source')
    _require(offset < row['available_code_bytes'], 'Offset outside available overlay')
    size = min(max_bytes, row['available_code_bytes'] - offset)
    begin = row['code_file_offset'] + offset
    decoder, formatter = Decoder(16, data[begin:begin + size], ip=offset), Formatter(FormatterSyntax.INTEL)
    instructions = []
    consumed = 0
    for inst in decoder:
        instructions.append({'overlay_offset': inst.ip, 'source_file_offset': begin + consumed,
                             'size': inst.len, 'bytes': data[begin + consumed:begin + consumed + inst.len].hex(),
                             'text': formatter.format(inst), 'invalid': inst.code == Code.INVALID})
        consumed += inst.len
        if len(instructions) >= max_instructions or inst.code == Code.INVALID:
            break
    return {'format': 'fdisbull-rtlink-disassembly-1', 'source_sha256': report['source_sha256'],
            'overlay_id': overlay_id, 'code_sha256': row['code_sha256'],
            'address_space': 'overlay-relative-unrelocated', 'instructions': instructions,
            'decoded_bytes': consumed, 'selected_bytes': size,
            'reachable': 'unknown', 'runtime_mapping_verified': False,
            'scope': 'Linear candidate instructions only; data and indirect overlay transitions remain unresolved'}
