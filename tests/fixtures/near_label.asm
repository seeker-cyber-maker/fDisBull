; Label. Bare DOS COM, 386+, real mode entry, exclusively for emulator tests.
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
    lea edi,[ebx+count-$$]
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

; In ordinary play, refresh a static badge and return to the same idle
; boundary. The input is just a label, never a path or an OS request.
round:
    lea eax,[ebx+caption-$$]
    call copy_label
    mov eax,3
    jmp short ready

times 0d0h-($-$$) db 90h
copy_label:
    mov esi,eax
    xor eax,eax
.next:
    mov cl,[esi+eax]
    test cl,cl
    jz .done
    mov [edi+eax+4],cl
    inc eax
    cmp eax,15
    jb .next
.done:
    mov byte [edi+eax+4],0
    mov [edi],eax
    ret

times 100h-($-$$) db 0
count: dd 0ffffffffh
display: times 16 db '.'
guard: db 'SAFE'
times 120h-($-$$) db 0
caption: db 'HOME',0
times 200h-($-$$) db 0
stack_low: times 4096 db 0
stack_top: times 256 db 0
