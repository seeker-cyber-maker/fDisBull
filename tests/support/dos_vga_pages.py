"""Shared 640 by 480 guest page setup for the native VGA comparisons."""

PLANAR_SETUP = '''\
    mov ax,12h
    int 10h
    call palette
    mov ax,0a000h
    mov es,ax
    xor bx,bx
.plane:
    mov dx,3c4h
    mov al,2
    out dx,al
    inc dx
    mov cx,bx
    mov al,1
    shl al,cl
    out dx,al
    xor di,di
    mov al,[pattern+bx]
    mov cx,239*80
    rep stosb
    not al
    mov cx,240*80
    rep stosb
    mov al,[last_row+bx]
    mov cx,80
    rep stosb
    inc bx
    cmp bx,4
    jb .plane
'''.removesuffix('\n')

BANKED_PAGE = '''\
    push ds
    pop es
    mov di,vbe_info
    mov ax,4f01h
    mov cx,101h
    int 10h
    cmp ax,4fh
    jne .fault
    push cs
    pop ds
    cmp word [vbe_info+6],64
    jne .fault
    cmp word [vbe_info+8],0a000h
    jne .fault
    cmp word [vbe_info+16],640
    jne .fault
    cmp word [vbe_info+18],640
    jne .fault
    cmp word [vbe_info+20],480
    jne .fault
    cmp byte [vbe_info+25],8
    jne .fault
    cmp word [vbe_info+4],0
    je .fault
    mov ax,64
    xor dx,dx
    div word [vbe_info+4]
    test dx,dx
    jnz .fault
    mov [bank_step],ax
    mov ax,4f02h
    mov bx,101h
    int 10h
    cmp ax,4fh
    jne .fault
    call palette
    mov word [bank],0
.window:
    mov ax,[bank]
    mul word [bank_step]
    mov dx,ax
    mov ax,4f05h
    xor bx,bx
    int 10h
    cmp ax,4fh
    jne .fault
    push cs
    pop ds
    mov ax,0a000h
    mov es,ax
    xor di,di
    mov al,[bank]
    inc al
    mov ah,al
    mov cx,32768
    cmp word [bank],4
    jne .fill
    mov cx,(640*480-4*65536)/2
.fill:
    rep stosw
    inc word [bank]
    cmp word [bank],5
    jb .window
    ret
.fault:
    mov ax,4c01h
    int 21h

'''.removesuffix('\n')

PALETTE_DATA = '''\
    push cs
    pop ds
    cld
    mov dx,3dah
    in al,dx
    mov dx,3c0h
    xor bx,bx
.attribute:
    mov al,bl
    out dx,al
    out dx,al
    inc bl
    cmp bl,16
    jb .attribute
    mov al,14h
    out dx,al
    xor al,al
    out dx,al
    mov al,20h
    out dx,al
    mov dx,3c8h
    xor al,al
    out dx,al
    inc dx
    mov si,colors
    mov cx,48
    rep outsb
    ret

pattern: db 55h,33h,0fh,0ffh
last_row: db 0aah,55h,0,0ffh
advance: db 0
bank_step: dw 0
bank: dw 0
vbe_info: times 256 db 0
'''.removesuffix('\n')
