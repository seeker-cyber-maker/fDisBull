; Cooperative score example, assembled with NASM -f bin.
; Stop at "ready" to read a request. The application applies one decision.
bits 16
org 100h
    jmp short start
    db 'SCOR'
    dw ready, applied, counters
start:
    mov ax, 3
    int 10h
    push cs
    pop ds
    push cs
    pop es
    cld
    mov di, counters
    xor ax, ax
    mov cx, 5
    rep stosw
request:
    inc dword [sequence]
    mov word [region], 7
    mov word [left], 7
    mov word [right], 5
    mov di, command
    xor ax, ax
    mov cx, 43
    rep stosw
ready:
    cmp word [command], 0
    je ready
    cmp word [command], 1
    je original
    cmp word [command], 2
    je replacement
    cmp word [command], 3
    jne failed
    inc word [cancelled]
    jmp applied
original:
    inc word [additions]
    mov ax, [left]
    add ax, [right]
    mov [score], ax
    jmp applied
replacement:
    inc word [replacements]
    mov ax, [result]
    mov [score], ax
    mov cx, [length]
    cmp cx, 80
    ja failed
    mov [displayed], cx
    jcxz applied
    mov si, message
print:
    lodsb
    mov ah, 0eh
    mov bx, 7
    int 10h
    loop print
applied:
    nop
    cmp dword [sequence], 3
    jb request
    mov ax, 4c25h
    int 21h
failed:
    mov ax, 4c01h
    int 21h

; Fixed 106-byte trailer. Only the final 86 bytes are a host reply.
    db 'FDBUIL1',0
    dw ready
region:    dw 0
sequence:  dd 0
left:      dw 0
right:     dw 0
command:   dw 0
result:    dw 0
length:    dw 0
message:   times 80 db 0
; Application data lives past the loaded file, in the program's own segment.
counters:
additions equ counters
replacements equ counters + 2
cancelled equ counters + 4
score equ counters + 6
displayed equ counters + 8
