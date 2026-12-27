"""A cooperative DOS ledger that needs two memory managers and an open cursor."""
from struct import unpack

from support.dos_process_fixture import assemble


PAYLOAD = b'guest-book-1234!'
LABELS = ('wait_shift', 'ready', 'read_end', 'painted', 'closing', 'closed', 'confirmed', 'report', 'payload')
SOURCE = r"""
bits 16
org 100h
    jmp near start
    db 'QLED'
    dw wait_shift, ready, read_end, painted, closing, closed, confirmed, report, payload
start:
    push cs
    pop ds
    cld
    ; Store the first eight bytes in an allocated, locked XMS block.
    mov ax,4300h
    int 2fh
    cmp al,80h
    jne failed
    mov ax,4310h
    int 2fh
    mov [api],bx
    mov [api+2],es
    mov ah,9
    mov dx,4
    call far [api]
    cmp ax,1
    jne failed
    mov [xms],dx
    mov [save_xms+10],dx
    mov [load_xms+4],dx
    mov [save_xms+8],ds
    mov [load_xms+14],ds
    mov si,save_xms
    mov ah,0bh
    call far [api]
    cmp ax,1
    jne failed
    mov dx,[xms]
    mov ah,0ch
    call far [api]
    cmp ax,1
    jne failed
    mov [physical],bx
    mov [physical+2],dx
    ; Put each remaining four-byte part in a different EMS logical page.
    mov ah,41h
    int 67h
    test ah,ah
    jnz failed
    mov [window],bx
    mov ah,43h
    mov bx,2
    int 67h
    test ah,ah
    jnz failed
    mov [ems],dx
    xor bx,bx
    call map_page
    mov si,payload+8
    call save_part
    mov bx,1
    call map_page
    mov si,payload+12
    call save_part
    ; Create only a new file on the private launch disk.
    mov ah,5bh
    xor cx,cx
    mov dx,name
    int 21h
    jc failed
    mov [file],ax
    mov bx,ax
    mov ah,40h
    mov cx,16
    mov dx,payload
    int 21h
    jc failed
    cmp ax,16
    jne failed
    mov ax,4200h
    xor cx,cx
    xor dx,dx
    int 21h
    jc failed
    ; Remove the conventional-memory source before the split read.
    push ds
    pop es
    mov di,payload
    mov cx,8
    xor ax,ax
    cld
    rep stosw
    mov ah,3fh
    mov dx,from_file
    mov cx,5
    int 21h
    jc failed
    cmp ax,5
    jne failed
    mov ax,4201h
    xor cx,cx
    xor dx,dx
    int 21h
    jc failed
    mov [cursor],ax
    cmp ax,5
    jne failed
    test dx,dx
    jnz failed
    mov ax,13h
    int 10h
    mov dx,3c8h
    mov al,1
    out dx,al
    inc dx
    mov si,palette
    mov cx,6
    cld
    rep outsb
    mov ax,0101h
    call paint
%ifdef LEDGER_TONES
    mov ax,1193
    call tone
%endif
drain:
    mov ah,1
    int 16h
    jz wait_shift
    xor ah,ah
    int 16h
    jmp drain
wait_shift:
    mov ah,2
    int 16h
    test al,2
    jz wait_shift
    mov [shift],al
    mov word [stage],1
ready:
    nop
    mov ah,1
    int 16h
    jz ready
    xor ah,ah
    int 16h
    mov [key],ax
    cmp ax,1e41h
    jne failed
    ; No reopen or seek after the checkpoint. Read the suffix and EOF.
    mov bx,[file]
    mov ah,3fh
    mov cx,12
    mov dx,from_file+5
    int 21h
    jc failed
    mov [remaining],ax
    cmp ax,11
    jne failed
    mov ah,3fh
    mov cx,1
    mov dx,spare
    int 21h
    jc failed
    mov [eof],ax
    test ax,ax
    jnz failed
read_end:
    nop
    ; Copy out the current page, then remap the same window to page zero.
    mov di,from_memory+12
    call read_part
    xor bx,bx
    call map_page
    mov di,from_memory+8
    call read_part
    mov dx,[ems]
    mov ah,45h
    int 67h
    test ah,ah
    jnz failed
    mov dx,[xms]
    mov ah,0dh
    call far [api]
    cmp ax,1
    jne failed
    mov si,load_xms
    mov ah,0bh
    call far [api]
    cmp ax,1
    jne failed
    mov dx,[xms]
    mov ah,0ah
    call far [api]
    cmp ax,1
    jne failed
    push ds
    pop es
    mov si,from_file
    mov di,from_memory
    mov cx,16
    cld
    repe cmpsb
    jne failed
    mov word [stage],2
%ifdef LEDGER_TONES
    mov ax,2386
    call tone
%endif
    mov ax,0202h
    call paint
painted:
    nop
    mov ah,2
    int 16h
    test al,2
    jnz painted
%ifdef LEDGER_TONES
    call quiet
%endif
    mov ah,1
    int 16h
    jnz failed
    ; Closing a dirty FAT file can wait on host disk I/O. Keep it outside
    ; the sampled VGA interval and expose both boundaries independently.
    mov bx,[file]
closing:
    mov ah,3eh
    int 21h
    jc failed
closed:
    nop
    ; A separate read-only open now checks the committed guest file. This
    ; happens only after the original cursor, EOF and close were observed.
    mov ax,3d00h
    mov dx,name
    int 21h
    jc failed
    mov bx,ax
    mov ah,3fh
    mov cx,16
    mov dx,payload
    int 21h
    jc failed
    cmp ax,16
    jne failed
    mov ah,3eh
    int 21h
    jc failed
    push ds
    pop es
    mov si,payload
    mov di,from_memory
    mov cx,16
    cld
    repe cmpsb
    jne failed
confirmed:
    nop
    mov ax,3
    int 10h
    mov ax,4c2ah
    int 21h
failed:
%ifdef LEDGER_TONES
    call quiet
%endif
    mov ax,4c01h
    int 21h
%ifdef LEDGER_TONES
tone:
    push ax
    mov al,0b6h
    out 43h,al
    pop ax
    out 42h,al
    mov al,ah
    out 42h,al
    in al,61h
    or al,3
    out 61h,al
    ret
quiet:
    in al,61h
    and al,0fch
    out 61h,al
    ret
%endif
map_page:
    mov dx,[ems]
    mov ax,4400h
    int 67h
    test ah,ah
    jnz failed
    ret
save_part:
    mov es,[window]
    mov di,512
    mov cx,2
    cld
    rep movsw
    ret
read_part:
    push ds
    pop es
    push ds
    mov ds,[window]
    mov si,512
    mov cx,2
    cld
    rep movsw
    pop ds
    ret
paint:
    mov dx,0a000h
    mov es,dx
    xor di,di
    mov cx,32000
    cld
    rep stosw
    ret
save_xms:
    dd 8
    dw 0,payload,0,0
    dd 256
load_xms:
    dd 8
    dw 0
    dd 256
    dw 0,from_memory,0
api dd 0
palette db 63,0,0,0,63,0
name db 'FBOOK.BIN',0
spare db 0ffh
payload db 'guest-book-1234!'
report:
stage dw 0
xms dw 0
ems dw 0
window dw 0
file dw 0
cursor dw 0
shift dw 0
key dw 0
remaining dw 0
eof dw 0ffffh
physical dd 0
from_file times 16 db 0
from_memory times 16 db 0
"""


def ledger(directory, nasm, *, tones=False):
    source = '%define LEDGER_TONES 1\n' + SOURCE if tones else SOURCE
    code = assemble(directory, 'ledger', source, nasm)
    if code[3:7] != b'QLED':
        raise ValueError('Missing DOS ledger symbol table')
    positions = dict(zip(LABELS, unpack('<9H', code[7:25]), strict=True))
    return code, positions
