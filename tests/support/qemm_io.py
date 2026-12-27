"""Authored DOS client for disk cursor and character-device continuation under QEMM."""
import struct

from support.dos_process_fixture import assemble


PROGRAM = r'''
bits 16
org 0x100
    jmp near start
    db 'QIO1'
    dw saved, consumed, report, output
start:
    mov ax,0x3d02
    mov dx,nul
    int 0x21
    jc failed
    mov bx,ax
    mov [device],ax
    mov ax,0x4400
    int 0x21
    jc failed
    mov [devinfo],dx
    test dl,0x80
    jz failed

    ; Create only a new scratch name on the launcher's private writable disk.
    mov ah,0x5b
    xor cx,cx
    mov dx,filename
    int 0x21
    jc failed
    mov bx,ax
    mov [file],ax
    mov ax,0x4400
    int 0x21
    jc failed
    mov [fileinfo],dx
    test dl,0x80
    jnz failed
    mov ah,0x40
    mov cx,16
    mov dx,pattern
    int 0x21
    jc failed
    cmp ax,16
    jne failed

    mov ax,0x4200
    xor cx,cx
    xor dx,dx
    int 0x21
    jc failed
    mov ah,0x3f
    mov cx,5
    mov dx,output
    int 0x21
    jc failed
    cmp ax,5
    jne failed
    mov ax,0x4201
    xor cx,cx
    xor dx,dx
    int 0x21
    jc failed
    test dx,dx
    jnz failed
    mov [cursor],ax
    cmp ax,5
    jne failed
saved:
    nop
    ; No seek or reopen here. This read depends on the saved handle cursor.
    mov bx,[file]
    mov ah,0x3f
    mov cx,16
    mov dx,output+5
    int 0x21
    jc failed
    mov [remaining],ax
    cmp ax,11
    jne failed
    cld
    mov si,output
    mov di,pattern
    mov cx,16
    repe cmpsb
    jne failed
    mov ah,0x3f
    mov cx,1
    mov dx,output+16
    int 0x21
    jc failed
    mov [eof],ax
    test ax,ax
    jnz failed
    mov ah,0x3e
    int 0x21
    jc failed

    mov bx,[device]
    mov ah,0x40
    mov cx,16
    mov dx,output
    int 0x21
    jc failed
    mov [written],ax
    cmp ax,16
    jne failed
    mov ah,0x3f
    mov cx,1
    mov dx,output+16
    int 0x21
    jc failed
    mov [nullread],ax
    test ax,ax
    jnz failed
    mov ah,0x3e
    int 0x21
    jc failed
consumed:
    nop
    mov ax,0x4c2a
    int 0x21
failed:
    mov ax,0x4cff
    int 0x21
filename db 'FDBQIO.TMP',0
nul db 'NUL',0
pattern db 'file:',0,0x1a,0xff,'abcdefgh'
report:
device dw 0
file dw 0
devinfo dw 0
fileinfo dw 0
cursor dw 0
remaining dw 0xffff
eof dw 0xffff
written dw 0xffff
nullread dw 0xffff
output times 21 db 0xcc
'''


def io_client(directory, nasm):
    data = assemble(directory, 'qemm-io', PROGRAM, nasm)
    assert data[3:7] == b'QIO1'
    return data, dict(zip(('saved', 'consumed', 'report', 'output'), struct.unpack_from('<4H', data, 7),
                          strict=True))


def handles(debug, addr, *, consumed):
    def read(name, count):
        return bytes.fromhex(debug.memory(addr[name], length=count, space='virtual')['hex'])

    device, file, devinfo, fileinfo, cursor, *results = struct.unpack('<9H', read('report', 18))
    assert device != file and devinfo & 0x80 and not fileinfo & 0x80
    assert cursor == 5
    assert results == ([11, 0, 16, 0] if consumed else [65535] * 4)
    expected = b'file:\0\x1a\xffabcdefgh' if consumed else b'file:'
    assert read('output', 21) == expected.ljust(21, b'\xcc')
    return device, file, devinfo, fileinfo, cursor
