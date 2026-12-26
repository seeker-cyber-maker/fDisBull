; Orbit. Standalone bare DOS emulator demonstration. No memory manager.
; Requires 3 MiB guest RAM, exclusive use of 23F000h..2500FFh.
bits 16
org 100h
%define BASE 240000h
%define TOP  250000h
    nop
    cli
    in al,92h
    or al,2
    and al,0feh
    out 92h,al
    xor ebx,ebx
    mov bx,cs
    shl ebx,4
    add ebx,100h
    ; NASM 2 and 3 disagree on the order of these two equivalent
    ; prefixes. Keep the exact COM bytes used by the debugger tests.
    db 67h, 66h
bits 32
    lea eax,[ebx+flat-$$]
bits 16
    mov [landing],eax
    db 67h, 66h
bits 32
    lea eax,[ebx+gdt-$$]
bits 16
    mov [gdtr+2],eax
    o32 lgdt [gdtr]
    mov eax,cr0
    or al,1
    mov cr0,eax
    jmp dword far [landing]
align 16,db 0
landing: dd 0
    dw 8,0
gdtr: dw 23
    dd 0
    dw 0
gdt: dq 0,0x00cf9b000000ffff,0x00cf93000000ffff
bits 32
flat:
    mov ax,10h
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov esp,TOP
    cld
    lea esi,[ebx+image-$$]
    mov edi,BASE
    ; Fixed-size load avoids REP single-step variations.
    times 40 movsd
    mov ebx,BASE
    mov edi,BASE+80h
    mov edx,BASE+88h
    mov eax,3
    jmp ebx
times 100h-($-$$) db 0
image:
ready:
    nop
skip:
    jmp short round
unused: times 32 db 90h
times 30h-($-image) db 90h
round:
    call award
award_done:
    nop
badge_call:
    call badge
badge_done:
    mov eax,3
    jmp short ready
times 50h-($-image) db 90h
award:
    mov [edi+4],eax
    add [edi],eax
    mov eax,[edi]
    ret
times 60h-($-image) db 90h
badge:
    xor eax,eax
.next:
    mov cl,[edx+eax]
    test cl,cl
    jz .done
    mov [edi+eax+16],cl
    inc eax
    cmp eax,7
    jb .next
.done:
    mov byte [edi+eax+16],0
    ret
times 80h-($-image) db 0
score: dd 0
last: dd 0
title_text: db 'ORBIT',0,0,0
display: dq 0
times 0a0h-($-image) db 0
