"""Authored DOS memory-manager clients. No driver or disk bytes are embedded."""
import struct

from support.dos_process_fixture import assemble


def xms_client(directory, nasm):
    code = assemble(directory, 'xms-client', r"""
bits 16
org 100h
    mov ax,4300h
    int 2fh
    cmp al,80h
    jne absent
    mov ax,4310h
    int 2fh
    mov [api],bx
    mov [api+2],es
    xor ah,ah
    call far [api]
    mov [version],ax
    mov ah,9
    mov dx,4
    call far [api]
    cmp ax,1
    jne fail
    mov [handle],dx
    mov [to_xms+10],dx
    mov [from_xms+4],dx
    mov [to_xms+8],ds
    mov [from_xms+14],ds
    mov si,to_xms
    mov ah,0bh
    call far [api]
    cmp ax,1
    jne fail
    mov dx,[handle]
    mov ah,0ch
    call far [api]
    cmp ax,1
    jne fail
    mov [physical],bx
    mov [physical+2],dx
    push ds
    pop es
    cld
    xor ax,ax
    mov di,source
    mov cx,512
    rep stosw
    mov byte [stage],1
locked:
    nop
    mov dx,[handle]
    mov ah,0dh
    call far [api]
    cmp ax,1
    jne fail
    mov si,from_xms
    mov ah,0bh
    call far [api]
    cmp ax,1
    jne fail
    mov dx,[handle]
    mov ah,0ah
    call far [api]
    cmp ax,1
    jne fail
    mov byte [stage],2
released:
    nop
    mov ax,4c2ah
    int 21h
absent:
    mov ax,4c50h
    int 21h
fail:
    mov ax,4c51h
    int 21h
api: dd 0
stage: db 0
version: dw 0
handle: dw 0
physical: dd 0
; XMS move descriptors use segment:offset for handle zero and a byte
; offset otherwise. Each transfer starts 896 bytes into the 4 KiB block.
to_xms:
    dd 1024
    dw 0,source,0,0
    dd 896
from_xms:
    dd 1024
    dw 0
    dd 896
    dw 0,destination,0
source:
%assign i 0
%rep 1024
    db (i*73 + (i>>3) + 19) & 255
%assign i i+1
%endrep
destination: times 1024 db 0cch
    db 'XMS1'
    dw locked,released,stage,source,destination
""", nasm)
    if code[-14:-10] != b'XMS1':
        raise ValueError('Missing XMS symbol table')
    names = ('locked', 'released', 'stage', 'source', 'destination')
    return code, dict(zip(names, struct.unpack('<5H', code[-10:]), strict=True))


def ems_client(directory, nasm):
    """Use two logical EMS pages in the same 16 KiB window under V86."""
    return assemble(directory, 'ems-client', r"""
bits 16
org 100h
    ; The raw boot adapter has no PSP binding. Use three far return
    ; instructions in our COM allocation as stable debugger boundaries.
    mov ax,cs
    cmp ax,6000h
    jae refused
    cmp word [2],7200h
    jb refused
    mov ax,7000h
    mov es,ax
    mov byte [es:1234h],0cbh
    mov byte [es:1244h],0cbh
    mov byte [es:1254h],0cbh
    mov word [es:1200h],'EM'
    mov word [es:1202h],'S1'
    mov word [es:1204h],0
    mov [es:1206h],cs
    mov ah,40h
    int 67h
    or ah,ah
    jnz failed
    mov ah,41h
    int 67h
    or ah,ah
    jnz failed
    mov [frame],bx
    mov ah,43h
    mov bx,2
    int 67h
    or ah,ah
    jnz failed
    mov [handle],dx
    mov [es:1208h],dx
    mov ax,[frame]
    mov [es:120ah],ax
    xor bx,bx
    call map
    mov ax,1357h
    call fill
    mov bx,1
    call map
    mov ax,2468h
    call fill
    mov byte [es:1204h],1
    call 7000h:1234h
    xor bx,bx
    call map
    mov ax,1357h
    call verify
    mov byte [es:1204h],2
    call 7000h:1244h
    mov bx,1
    call map
    mov ax,2468h
    call verify
    mov byte [es:1204h],3
    call 7000h:1234h
    mov dx,[handle]
    mov ah,45h
    int 67h
    or ah,ah
    jnz failed
    mov byte [es:1204h],4
    call 7000h:1254h
    mov ax,4c2ah
    int 21h
failed:
    mov [es:1205h],ah
    mov byte [es:1204h],0ffh
    call 7000h:1254h
refused:
    mov ax,4c51h
    int 21h
map:
    mov dx,[handle]
    mov ax,4400h
    int 67h
    or ah,ah
    jnz failed
    ret
fill:
    push es
    mov es,[frame]
    xor di,di
    mov cx,8192
    cld
.word:
    stosw
    add ax,101h
    loop .word
    pop es
    ret
verify:
    push es
    mov es,[frame]
    xor di,di
    mov cx,8192
    cld
.word:
    scasw
    jne .error
    add ax,101h
    loop .word
    pop es
    ret
.error:
    pop es
    mov ah,0feh
    jmp failed
frame: dw 0
handle: dw 0
""", nasm)


def hma_client(directory, nasm):
    """Request HMA ownership and distinguish a high word from its low alias."""
    code = assemble(directory, 'hma-client', r"""
bits 16
org 100h
    mov ax,4300h
    int 2fh
    cmp al,80h
    jne failed
    mov ax,4310h
    int 2fh
    mov [api],bx
    mov [api+2],es
    mov ah,1
    mov dx,0ffffh
    call far [api]
    cmp ax,1
    jne failed
    mov ah,7
    call far [api]
    mov [prior],ax
    mov ah,5
    call far [api]
    cmp ax,1
    jne failed
    mov ah,7
    call far [api]
    mov [enabled],ax
    cmp ax,1
    jne failed
    ; Do not write until the CPU has observed two distinct backing words.
    ; Choose a pair in the allocated HMA and conventional RAM, with the
    ; low address used only for comparison. Keep IRQs out of this interval.
    pushf
    cli
    xor ax,ax
    mov fs,ax
    dec ax
    mov es,ax
    mov di,500h
search:
    mov ax,[fs:di]
    mov bx,[es:di+10h]
    cmp ax,bx
    jne found
    add di,2
    cmp di,0f000h
    jb search
    popf
    jmp failed
found:
    mov [offset_low],di
    mov [low],ax
    mov [old_high],bx
    not ax
    cmp ax,bx
    jne distinct
    xor ax,1
distinct:
    mov [es:di+10h],ax
    mov [marker],ax
written:
    nop
    mov bx,[old_high]
    mov [es:di+10h],bx
    popf
    push ds
    pop es
    mov ah,6
    call far [api]
    mov [disable_result],ax
    mov [disable_error],bl
    mov ah,7
    call far [api]
    mov [after],ax
    mov ah,2
    call far [api]
    cmp ax,1
    jne failed
released:
    nop
    mov ax,4c2ah
    int 21h
failed:
    mov ax,4c51h
    int 21h
api: dd 0
prior: dw 0
enabled: dw 0
offset_low: dw 0
low: dw 0
old_high: dw 0
marker: dw 0
after: dw 0ffffh
disable_result: dw 0ffffh
disable_error: db 0ffh
    db 'HMA1'
    dw written,released,prior
""", nasm)
    if code[-10:-6] != b'HMA1':
        raise ValueError('Missing HMA symbol table')
    return code, dict(zip(('written', 'released', 'report'), struct.unpack('<3H', code[-6:]), strict=True))


def a20_boot_sector(directory, nasm, *, bios=False):
    """Standalone real-mode guest using either port 92h or BIOS INT 15h."""
    name = 'a20-bios' if bios else 'a20-boot'
    preamble = '%define A20_BIOS 1' if bios else ''
    sector = assemble(directory, name, preamble + r"""
bits 16
org 7c00h
%define LOW 8000h
%define HIGH (LOW + 10h)   ; FFFF:8010 = physical 108000h with A20 on
    cli
    jmp 0:start
start:
    xor ax,ax
    mov ss,ax
    mov sp,7c00h
    mov ds,ax
    dec ax
    mov es,ax

%ifdef A20_BIOS
    ; Set carry before each call so an unchanged flag cannot signal success.
    xor bx,bx
    mov ax,2403h
    stc
    int 15h
    mov [report+10],ah
    setc byte [report+11]
    mov [report+12],bx
%endif

%macro gate 1
%ifdef A20_BIOS
    mov ax,2400h+%1
    stc
    int 15h
    mov [report+8],ah
    setc byte [report+9]
%else
    ; Only change bit 1 of system control port A. Never assert reset (bit 0).
    in al,92h
    and al,0fch
%if %1
    or al,2
%endif
    out 92h,al
%endif
%endmacro

; Record query or latch and actual CPU loads separately. Break at the NOP
; after both reads. The checkpoint thus precedes the next instruction.
%macro sample 2
    mov byte [report],%1
%ifdef A20_BIOS
    mov ax,2402h
    stc
    int 15h
    mov [report+6],ah
    setc byte [report+7]
%else
    in al,92h
%endif
    mov [report+1],al
    mov ax,[LOW]
    mov [report+2],ax
    mov ax,[es:HIGH]
    mov [report+4],ax
%2:
    nop
%endmacro

    gate 1
    mov word [LOW],1357h
    mov word [es:HIGH],2468h
    sample 0,seeded
    gate 0
    sample 1,closed
    ; First post-load action repeats both CPU reads before any gate write.
    sample 2,closed_again
    mov word [es:HIGH],0b10ch
    sample 3,alias_write
    gate 1
    sample 4,opened
    sample 5,opened_again
    mov word [es:HIGH],4d2eh
    sample 6,high_write
    gate 0
    sample 7,closed_final
    hlt
    jmp short closed_final
report:
    times 6 db 0
%ifdef A20_BIOS
    times 8 db 0ffh
%endif
    times 486-($-$$) db 0
    db 'A20!'
    dw report,seeded,closed,closed_again,alias_write
    dw opened,opened_again,high_write,closed_final
    times 510-($-$$) db 0
    dw 0aa55h
""", nasm)
    if len(sector) != 512 or sector[486:490] != b'A20!' or sector[-2:] != b'\x55\xaa':
        raise ValueError('Invalid A20 boot sector')
    report, *stops = struct.unpack_from('<9H', sector, 490)
    return sector, report, stops


def check_a20_bios_status(status, query, enabled):
    """Validate the firmware replies independently of CPU and RAM observations."""
    query_ah, query_cf, set_ah, set_cf, support_ah, support_cf, methods = struct.unpack('<6BH', status)
    for operation, ah, carry in (('support', support_ah, support_cf),
                                 ('switch', set_ah, set_cf), ('query', query_ah, query_cf)):
        if carry or ah:
            raise ValueError(f'A20 BIOS {operation} failed: CF={carry}, AH={ah:#x}, replies={status.hex()}')
    if not methods & 3:
        raise ValueError(f'A20 BIOS support reports no standard gate method: BX={methods:#x}')
    if query != int(enabled):
        raise ValueError(f'A20 BIOS query mismatch: AL={query:#x}, expected {int(enabled)}')
    return methods


def xms_a20_client(directory, nasm, *, nested=False):
    """A COM client using only local XMS locks to control A20 on a private boot disk."""
    preamble = '%define NESTED_STOP 1' if nested else ''
    return assemble(directory, 'xms-a20', preamble + r"""
bits 16
org 100h
    ; As in the EMS probe, reserve known stop addresses within our PSP allocation.
    mov ax,cs
    cmp ax,6000h
    jae refused
    cmp word [2],7200h
    jb refused
    mov ax,4300h
    int 2fh
    cmp al,80h
    jne refused
    mov ax,4310h
    int 2fh
    mov [api],bx
    mov [api+2],es
    mov ax,7000h
    mov fs,ax
    mov byte [fs:1234h],0cbh
    mov byte [fs:1244h],0cbh
%ifdef NESTED_STOP
    mov byte [fs:1254h],0cbh
%endif
    mov word [fs:1200h],'XM'
    mov word [fs:1202h],'20'
    mov dx,0ffffh
    mov ah,1
    call far [api]
    cmp ax,1
    jne refused
    ; Keep asynchronous DOS work out of the alias comparison. Only HMA
    ; memory held by this program is written, never the low comparison word.
    pushf
    cli
    mov ah,7
    call far [api]
    mov [fs:1210h],ax
    mov [fs:1212h],bl
    mov ah,5
    call far [api]
    mov [fs:1214h],ax
    mov [fs:1216h],bl
    cmp ax,1
    jne refused
    xor ax,ax
    mov gs,ax
    dec ax
    mov es,ax
    mov di,500h
find_pair:
    mov ax,[gs:di]
    mov bx,[es:di+10h]
    cmp ax,bx
    jne distinct
    add di,2
    cmp di,0f000h
    jb find_pair
    jmp refused
distinct:
    mov [fs:1206h],di
    mov [fs:1208h],bx
    not ax
    cmp ax,bx
    jne mark
    xor ax,1
mark:
    mov [fs:120ah],ax
    mov [es:di+10h],ax
%macro sample 2
    mov ah,7
    call far [api]
    mov [fs:1204h],al
    mov [fs:1205h],bl
    mov [fs:1217h],ah
    mov di,[fs:1206h]
    mov ax,[gs:di]
    mov [fs:120ch],ax
    mov ax,[es:di+10h]
    mov [fs:120eh],ax
    mov byte [fs:1213h],%1
    call 7000h:%2
%endmacro
%macro local 1
    mov ah,%1
    call far [api]
    mov [fs:1214h],ax
    mov [fs:1216h],bl
%endmacro
    sample 0,1234h
    local 6
    sample 1,1244h
    ; Re-query the driver and repeat the two loads before any new lock.
    sample 2,1234h
    local 5
    sample 3,1244h
    local 5
    cmp ax,1
    jne refused
%ifdef NESTED_STOP
    ; Keep tags 0..6 stable. Stop 7 captures the second lock before
    ; either release. The next XMS call after restore must be AH=06h.
    sample 7,1254h
%endif
    local 6
    sample 4,1234h
    ; Restore only after confirming the high address is still distinct.
    mov ax,[es:di+10h]
    cmp ax,[fs:120ah]
    jne refused
    cmp ax,[gs:di]
    je refused
    mov ax,[fs:1208h]
    mov [es:di+10h],ax
    local 6
    sample 5,1244h
    mov ah,2
    call far [api]
    mov [fs:1214h],ax
    mov [fs:1216h],bl
    sample 6,1234h
    popf
    mov ax,4c2ah
    int 21h
refused:
    mov ax,4c51h
    int 21h
api: dd 0
""", nasm)
