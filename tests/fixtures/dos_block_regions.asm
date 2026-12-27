; Two rounds of a cooperative score display. The guest adds each award to
; its own total and prints the text and decimal digits in mode 3.
bits 16
org 100h
    jmp short start
    db 'R2SC'
    dw ready, applied, counters
start:
    mov ax, 3
    int 10h
    push cs
    pop ds
    cld
    mov ax, 0b800h
    mov es, ax
    xor di, di
    mov word [total], 0
    mov word [rounds], 0
    mov word [letters], 0
    mov word [region], 11
    mov word [left], 4
    mov word [right], 9
request:
    inc dword [sequence]
    push es
    push di
    push ds
    pop es
    mov di, command
    xor ax, ax
    mov cx, 43
    rep stosw
    pop di
    pop es
ready:
    cmp word [command], 0
    je ready
    cmp word [command], 1
    je original
    cmp word [command], 2
    jne failed
    mov cx, [length]
    cmp cx, 80
    ja failed
    add [letters], cx
    mov si, message
    jcxz award
show:
    lodsb
    mov ah, 7
    stosw
    loop show
award:
    mov ax, [result]
    jmp accumulate
original:
    mov ax, [left]
    add ax, [right]
accumulate:
    add [total], ax
    mov ax, [total]
    cmp ax, 99
    ja failed
    aam
    add ax, 3030h
    mov dl, al
    mov al, ah
    mov ah, 7
    stosw
    mov al, dl
    stosw
    inc word [rounds]
applied:
    cmp word [rounds], 2
    je finish
    mov word [region], 29
    mov word [left], 7
    mov word [right], 4
    jmp request
finish:
    mov ax, [total]
    mov ah, 4ch
    int 21h
failed:
    mov ax, 4cffh
    int 21h

    db 'FDBUIL1', 0
    dw ready
region:   dw 0
sequence: dd 0
left:     dw 0
right:    dw 0
command:  dw 0
result:   dw 0
length:   dw 0
message:  times 80 db 0
; The private counters start immediately past the fixed protocol trailer.
counters:
total   equ counters
rounds  equ counters + 2
letters equ counters + 4
