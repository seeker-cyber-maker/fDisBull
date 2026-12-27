; Disposable FreeDOS file-continuation check. The host supplies INPUT.DAT.
; Stop at first and again at second. The second read must continue the open
; handle without a seek or a second open.
bits 16
org 100h
    push cs
    pop ds
    mov dx, filename
    mov ax, 3d00h
    int 21h
    jc failed
    mov bx, ax
    mov cx, 2
    mov dx, words_read
    mov ah, 3fh
    int 21h
    jc failed
    cmp ax, 2
    jne failed
first:
    nop
    mov dx, words_read + 2
    mov cx, 2
    mov ah, 3fh
    int 21h
    jc failed
    cmp ax, 2
    jne failed
    mov ah, 3eh
    int 21h
    jc failed
second:
    nop
    cmp word [words_read], 4241h
    jne failed
    cmp word [words_read+2], 4443h
    jne failed
    mov ax, 4c25h
    int 21h
failed:
    mov ax, 4c01h
    int 21h
filename: db 'INPUT.DAT',0
words_read: dd 0
db 'FDR1'
dw first, second, words_read
