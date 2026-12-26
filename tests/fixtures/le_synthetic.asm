; Tiny MZ loader for the two pages built by test_rust_dos_le_synthetic.py.
; DOS loads the complete file minus its 64-byte MZ header at CS:0.
%define CODE  0x210000
%define DATA  0x240000
%define PAGES (416 - 64)
bits 16
org PAGES + 4096 + 64

%ifdef DPMI
    ; With default EMS, enter from V86 through the built-in DPMI host.
    ; ES still names the PSP. Keep 16 KiB including our SP at CS:2000h.
    push cs
    pop ds
    mov bx, 0x400
    mov ah, 0x4a
    int 0x21
    jc fail

    mov ax, 0x1687
    int 0x2f
    test ax, ax
    jnz fail
    test bl, 1
    jz fail
    mov [host], di
    mov [host + 2], es
    mov bx, si
    mov ah, 0x48
    int 0x21
    jc fail
    mov es, ax
    mov ax, 1
    call far [host]
    jc fail

    ; A 32-bit client still starts in a 16-bit segment. Request
    ; committed memory covering both objects and the caller's stack.
    mov ax, 0x0504
    mov ebx, CODE
    mov ecx, DATA + 0x3000 - CODE
    mov edx, 1
    int 0x31
    jc fail
    cmp ebx, CODE
    jne fail

    xor ax, ax
    mov cx, 2
    int 0x31
    jc fail
    mov [entry + 4], ax
    mov bx, ax
    mov cx, 0xc0fb
    call flat
    mov bx, [entry + 4]
    add bx, 8
    mov cx, 0xc0f3
    call flat

    ; Source DS still points to the DOS image. ES is flat. Copy only
    ; the two object lengths, then relocate their absolute operands.
    ; NASM 2.16.03 emits F3 66 67 for both copies and 26 66 67 for
    ; both stores. Pin NASM 3.02's order below to keep all eight
    ; differing prefix bytes identical to the embedded DPMI stub.
    cli
    cld
    mov es, bx
    mov esi, PAGES
    mov edi, CODE
    mov ecx, 32
    db 0x67, 0x66, 0xf3, 0xa5        ; a32 rep movsd
    mov esi, PAGES + 4096
    mov edi, DATA
    mov ecx, 16
    db 0x67, 0x66, 0xf3, 0xa5        ; a32 rep movsd
    db 0x26, 0x67, 0x66, 0xc7, 0x05  ; mov dword [es:disp32], imm32
    dd CODE + 4, DATA
    db 0x26, 0x67, 0x66, 0xc7, 0x05
    dd CODE + 68, DATA + 1
    mov ds, bx
    mov ss, bx
    mov esp, DATA + 64
    mov eax, CODE
    jmp dword far [cs:entry]

flat:
    ; DPMI descriptors start with base zero. Set rights and 4 GiB limit.
    mov ax, 9
    int 0x31
    jc fail
    mov ax, 8
    mov cx, 0xffff
    mov dx, cx
    int 0x31
    jc fail
    ret

fail:
    mov ax, 0x4c01
    int 0x21
host: dd 0
entry: dd CODE
       dw 0

%else
    ; From real mode, install our own flat descriptors at ring zero.
    cli
    in al,92h
    or al,2
    and al,0feh
    out 92h,al
    push cs
    pop ds
    xor ebx,ebx
    mov bx,cs
    shl ebx,4
    mov eax,ebx
    add eax,gdt
    mov [gdtr+2],eax
    mov eax,ebx
    add eax,flat
    mov [target],eax
    lgdt [gdtr]
    mov eax,cr0
    or al,1
    mov cr0,eax
    jmp dword far [target]
target: dd 0
    dw 8
gdtr: dw 23
    dd 0
gdt: dq 0,0x00cf9b000000ffff,0x00cf93000000ffff
bits 32
flat:
    mov ax,16
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov esp,DATA+64
    cld
    lea esi,[ebx+PAGES]
    mov edi,CODE
    mov ecx,32
    rep movsd
    lea esi,[ebx+PAGES+4096]
    mov edi,DATA
    mov ecx,16
    rep movsd
    ; Apply the two absolute pointer fixups to the copied code.
    mov dword [CODE+4],DATA
    mov dword [CODE+68],DATA+1
    mov eax,CODE
    jmp eax
%endif
