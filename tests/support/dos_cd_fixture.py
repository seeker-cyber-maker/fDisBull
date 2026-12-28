"""Original data-only ISO, CD file cursor client, and independent observable checks."""
from hashlib import sha256
import struct

from support.dos_process_fixture import assemble


def data_disc(content=b'READONLY', *, edge=False):
    def both(value, width):
        return value.to_bytes(width, 'little') + value.to_bytes(width, 'big')

    def entry(name, sector, size, directory=False):
        length = 33 + len(name) + (len(name) % 2 == 0)
        item = bytearray(length)
        item[0] = length
        item[2:10] = both(sector, 4)
        item[10:18] = both(size, 4)
        item[18:25] = bytes([100, 1, 1, 0, 0, 0, 0])
        item[25] = 2 if directory else 0
        item[28:32] = both(1, 2)
        item[32] = len(name)
        item[33:33 + len(name)] = name
        return bytes(item)

    # Leave one 2 KiB sector of the 44 MiB combined budget for the C: file.
    sectors = 44 * 512 - 1 if edge else 64
    extent = sectors - 1 if edge else 21
    blocks = [bytearray(2048) for _ in range(sectors)]
    primary = blocks[16]
    primary[:7] = b'\x01CD001\x01'
    primary[8:40] = b'FREEDOS'.ljust(32)
    primary[40:72] = b'FDBDISC'.ljust(32)
    primary[80:88] = both(len(blocks), 4)
    primary[120:124] = primary[124:128] = both(1, 2)
    primary[128:132] = both(2048, 2)
    primary[132:140] = both(10, 4)
    primary[140:144] = (18).to_bytes(4, 'little')
    primary[148:152] = (19).to_bytes(4, 'big')
    primary[881] = 1
    root = entry(b'\0', 20, 2048, True)
    primary[156:190] = root
    blocks[17][:7] = b'\xffCD001\x01'
    for index, order in [(18, 'little'), (19, 'big')]:
        blocks[index][:10] = b'\1\0' + (20).to_bytes(4, order) + (1).to_bytes(2, order) + b'\0\0'
    catalog = root + entry(b'\1', 20, 2048, True) + entry(b'PROOF.TXT;1', extent, len(content))
    blocks[20][:len(catalog)] = catalog
    blocks[extent][:len(content)] = content
    return b''.join(blocks)


def raw_track(data):
    # Only framing and payloads are relevant to these fixture readers.
    sync = b'\0' + b'\xff' * 10 + b'\0'
    return b''.join(sync + b'\0\0\0\1' + data[n:n + 2048] + bytes(288)
                    for n in range(0, len(data), 2048))


def media(directory, kind):
    data = data_disc(edge=kind == 'edge')
    if kind in ('iso', 'edge'):
        source = directory / 'DATA.ISO'
        source.write_bytes(data)
    else:
        raw = kind == 'cue'
        binary = directory / ('DATA.BIN' if raw else 'DATA.ISO')
        binary.write_bytes(raw_track(data) if raw else data)
        source = directory / ('GAME.' + kind.upper())
        source.write_text(f'FILE "{binary.name}" BINARY\n TRACK 01 MODE1/{2352 if raw else 2048}\n'
                          ' INDEX 01 00:00:00\n')
    return source


def client(directory, nasm, mz):
    assembly = r"""; Authored DOS CD test. C: is the scratch disk. D: contains PROOF.TXT.
bits 16
%ifdef MZ
org 0
%else
org 100h
%endif
    mov [cs:psp],ds
    push cs
    pop ds
    mov ah,19h
    int 21h
    mov [results],al
    mov dx,companion
    mov ax,3d00h
    int 21h
    jc error
    mov bx,ax
    mov ah,3fh
    mov dx,results+31
    mov cx,4
    int 21h
    jc error
    cmp ax,4
    jne error
    mov ah,3eh
    int 21h
    jc error
    mov ax,1500h
    xor bx,bx
    int 2fh
    mov [results+1],bx
    mov [results+3],cx
    mov ax,150bh
    mov cx,3
    int 2fh
    mov [results+5],ax
    mov [results+7],bx
    mov dx,source
    mov ax,3d00h
    int 21h
    jc error
    mov [handle],ax
    mov bx,ax
    mov ah,3fh
    mov cx,4
    mov dx,results+9
    int 21h
    jc error
    cmp ax,4
    jne error
cut:
    mov bx,[handle]
    mov ah,3fh
    mov cx,4
    mov dx,results+13
    int 21h
    jc error
    cmp ax,4
    jne error
    mov ah,3eh
    int 21h
    jc error
    mov ax,3d02h
    mov dx,source
    int 21h
    jc denied_open
    mov bx,ax
    mov ah,40h
    mov cx,1
    mov dx,replacement
    int 21h
    jnc error
    mov [results+19],ax
    mov ah,3eh
    int 21h
    jc error
    jmp short create_file
denied_open:
    mov [results+17],ax
create_file:
    xor cx,cx
    mov ah,3ch
    mov dx,dest
    int 21h
    jnc error
    mov [results+21],ax
    mov ax,3d00h
    mov dx,source
    int 21h
    jc error
    mov bx,ax
    mov ah,3fh
    mov cx,8
    mov dx,results+23
    int 21h
    jc error
    cmp ax,8
    jne error
    mov ah,3eh
    int 21h
    jc error
done:
    mov ax,4c25h
    int 21h
error:
    mov ax,4c01h
    int 21h
source db 'D:\PROOF.TXT',0
dest db 'D:\NEW.TXT',0
companion db 'C:\SIDE.DAT',0
handle dw 0
replacement db 'X'
results times 35 db 0
psp dw 0
    dw cut-$$,done-$$,results-$$
"""
    module = assemble(directory, 'cd-read', ('%define MZ 1\n' if mz else '') + assembly, nasm)
    offsets = struct.unpack('<HHH', module[-6:])
    if mz:
        header = bytearray(32)
        header[:2] = b'MZ'
        struct.pack_into('<13H', header, 2, 32, 3, 0, 2, 0, 0xffff, 0, 0x400, 0, 0, 0, 0x1c, 0)
        module = bytes(header) + module.ljust(1024, b'\0')
    path = directory / ('CDTEST.EXE' if mz else 'CDTEST.COM')
    path.write_bytes(module)
    (directory / 'SIDE.DAT').write_bytes(b'SIDE')
    return path, offsets


def check_result(data, *, finished):
    assert len(data) == 37
    drive, count, first, is_cd, signature = struct.unpack_from('<BHHHH', data)
    assert (drive, count, first) == (2, 1, 3)
    assert is_cd != 0 and signature == 0xadad
    assert data[9:13] == b'READ' and data[31:35] == b'SIDE'
    if not finished:
        assert data[13:31] == bytes(18)
        return
    assert data[9:17] == data[23:31] == b'READONLY'
    denied_open, denied_write, denied_create = struct.unpack_from('<HHH', data, 17)
    assert bool(denied_open) != bool(denied_write)
    assert denied_create
    return (denied_open, denied_write, denied_create)


def check_input(source, kind, profile=None):
    """Bind the actual staged track separately from the expected cooked data."""
    track = source if kind in ('iso', 'edge') else source.with_name('DATA.BIN' if kind == 'cue' else 'DATA.ISO')
    raw = track.read_bytes()
    if kind == 'cue':
        assert raw == raw_track(data_disc())
        data = b''.join(raw[i + 16:i + 2064] for i in range(0, len(raw), 2352))
    else:
        data = raw
    assert data == data_disc(edge=kind == 'edge')
    digest = sha256(data).hexdigest()
    sources = [dict(size=file.stat().st_size, sha256=sha256(file.read_bytes()).hexdigest())
               for file in dict.fromkeys((source, track))]
    if profile is not None:
        assert profile['media']['sha256'] == digest and profile['media']['sources'] == sources
    return dict(iso_sha256=digest, track_sha256=sources[-1]['sha256'], source_sha256=sources[0]['sha256'])


def record(record_property, target, data, denied, inputs):
    for key, digest in inputs.items():
        record_property(key, digest)
    record_property('program_sha256', sha256(target.read_bytes()).hexdigest())
    record_property('read_sha256', sha256(data[9:17]).hexdigest())
    record_property('errors_open_write_create', ','.join(map(str, denied)))
    record_property('drives', 'C,D')
