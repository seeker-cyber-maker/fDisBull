; Authored 16-bit KEY.EXE module used by the offline client check.
bits 16
org 0
    push cs
    pop ds
    mov ax,13h
    int 10h
    cld
    mov dx,3c8h
    mov al,1
    out dx,al
    inc dx
    mov si,palette
    mov cx,6
    rep outsb
    mov ax,0a000h
    mov es,ax
drain:
    mov ah,1
    int 16h
    jz ready
    xor ax,ax
    int 16h
    jmp drain
ready:
    nop
    xor ax,ax
    int 16h
    mov [0100h],ax
    cmp al,'a'
    je red
    cmp al,'b'
    jne failed
    mov ax,0202h
    jmp paint
red:
    mov ax,0101h
paint:
    xor di,di
    mov cx,32000
    rep stosw
drawn:
    nop
wait_exit:
    mov ah,1
    int 16h
    jz wait_exit
    xor ax,ax
    int 16h
    cmp al,1bh
    jne failed
    mov ax,3
    int 10h
    mov ax,4c25h
    int 21h
failed:
    mov ax,4c01h
    int 21h
palette: db 63,0,0,0,63,0
    db 'KEY1'
    dw ready,drawn
