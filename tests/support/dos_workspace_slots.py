"""Authored DOS file position probe shared by both debugger backends."""
import struct

from support.dos_process_fixture import assemble

LEFT = b'abcdef'
RIGHT = b'0123456789' * 60
_FIELDS = ('ready', 'selection', 'done', 'left', 'alias', 'right', 'observed', 'status')


def slots(build, nasm):
    # Both directory entries are SLOT.DAT. Only the left handle is duplicated.
    # The two-byte write on the right starts at byte 511 of a 512-byte sector.
    code = assemble(build, 'shared-cursor', r"""
bits 16
org 100h
%macro open_slot 3
    mov dx, %1
    mov ax, %2
    int 21h
    jc fail
    mov [%3], ax
%endmacro
%macro transfer 4
    mov bx, [%1]
    mov ah, %2
    mov dx, %3
    mov cx, %4
    int 21h
    jc fail
    cmp ax, %4
    jne fail
%endmacro
%macro close_slot 1
    mov bx, [%1]
    mov ah, 3eh
    int 21h
    jc fail
%endmacro
%macro position_right 0
    mov bx, [right]
    mov ax, 4200h
    xor cx, cx
    mov dx, 510
    int 21h
    jc fail
    cmp ax, 510
    jne fail
    test dx, dx
    jnz fail
%endmacro
    push cs
    pop ds
    open_slot lname, 3d02h, left
    mov bx, [left]
    mov ah, 45h
    int 21h
    jc fail
    mov [alias], ax
    open_slot rname, 3d02h, right
    transfer alias, 40h, lpref, 2
    position_right
    transfer right, 40h, rpref, 1
    mov word [status], 1
ready:
    nop
selection:
    mov al, 'a'
    mov [choice], al
    sub al, 20h
    mov [upper], al
    transfer left, 40h, choice, 1
    close_slot left
    transfer alias, 3fh, observed, 1
    transfer right, 40h, upper, 2
    transfer right, 3fh, observed+1, 1
    close_slot right
    close_slot alias
    mov ah, 0dh
    int 21h
    open_slot lname, 3d00h, second
    transfer second, 3fh, observed+2, 6
    close_slot second
    open_slot rname, 3d00h, right
    position_right
    transfer right, 3fh, observed+8, 4
    close_slot right
    mov word [status], 2
done:
    nop
    mov ax, 4c2ah
    int 21h
fail:
    mov ax, 4c7fh
    int 21h
lname: db 'LEFT\SLOT.DAT',0
rname: db 'RIGHT\SLOT.DAT',0
lpref: db 'L>'
rpref: db 'R'
choice: db 0
upper: db 0, '!'
left: dw 0
alias: dw 0
right: dw 0
second: dw 0
observed: times 12 db 0
status: dw 0
    db 'CUR1'
    dw ready-100h,selection-100h,done-100h,left-100h,alias-100h,right-100h,observed-100h,status-100h
""", nasm)
    assert code[-20:-16] == b'CUR1'
    offsets = dict(zip(_FIELDS, struct.unpack_from('<8H', code, len(code) - 16), strict=True))
    assert code[offsets['selection']:offsets['selection'] + 2] == b'\xb0a'
    return code, offsets
