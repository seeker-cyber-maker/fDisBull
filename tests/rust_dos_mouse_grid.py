"""Build the DOS test program shared by controller and saved-script mouse checks."""
from struct import pack


def mouse_grid(mode, *, hide_text_cursor=False):
    # MGRID.COM sets a BIOS mode and resets the DOS mouse. Its first
    # five words hold the driver status, button count, mask and position.
    # Each press and release record is a running total followed by CX, DX.
    code = bytearray(b'\xeb\x2e' + bytes(46))
    code += bytes.fromhex(f'b8 {mode:02x}00 cd10')
    if mode == 3 and hide_text_cursor:
        # INT 10h, AH=01h sets the cursor shape. Bit 5 of CH hides it.
        code += bytes.fromhex('b401 b90020 cd10')
    code += bytes.fromhex('31c0 cd33 891e0401 a30201 85c0 0f84a400')
    # INT 33h functions 5 and 6 consume the count for one button.
    for button in range(3):
        for edge in (5, 6):
            address = 0x10c + 12 * button + 6 * (edge - 5)
            code += bytes.fromhex(f'bb {button:02x}00 b8 {edge:02x}00 cd33 85db 740c')
            code += b'\x01\x1e' + pack('<H', address)
            code += b'\x89\x0e' + pack('<H', address + 2)
            code += b'\x89\x16' + pack('<H', address + 4)
    # Read the current button mask and cursor. Loop over the events.
    code += bytes.fromhex('b80300 cd33 891e0601 890e0801 89160a01 e95cff ebfe')
    return bytes(code)
