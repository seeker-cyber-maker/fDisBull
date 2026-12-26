; Tally. Bare DOS COM, 386+, real mode entry, exclusively for emulator tests.
; All protected addresses use EBX = linear address of the first file byte.
bits 16
org 100h
    nop
    cli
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

times 40h-($-$$) db 0
bits 32
flat:
    mov ax,10h
    mov ds,ax
    mov es,ax
    mov ss,ax
    lea esp,[ebx+stack_top-$$]
    lea edi,[ebx+score-$$]
    cld
    mov eax,3
times 60h-($-$$) db 90h
ready:
    jmp short round
unused: times 32 db 90h
times 88h-($-$$) db 0
landing: dd 0
    dw 8
    dw 0
gdtr: dw 23
    dd 0
    dw 0
gdt: dq 0,0x00cf9b000000ffff,0x00cf93000000ffff

round:
    call award
award_done:
    nop
badge_call:
    call badge
badge_done:
    mov eax,3
    jmp short ready

times 0d0h-($-$$) db 90h
award:
    mov [edi+last-score],eax
    add [edi],eax
    mov eax,[edi]
    ret
times 0e0h-($-$$) db 90h
badge:
    mov edx,[edi+title_text-score]
    mov [edi+display-score],edx
    mov edx,[edi+title_text-score+4]
    mov [edi+display-score+4],edx
    ret

times 100h-($-$$) db 0
score: dd 0
last: dd 0
title_text: db 'STARS!7',0
display: dq 0
times 200h-($-$$) db 0
stack_low: times 4096 db 0
stack_top: times 256 db 0
