"""Boot an authored raw IDE disk. Requires NASM and the fDisBull QEMU build."""
import hashlib
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess

import pytest


BOOT = r"""
bits 16
org 0x7c00
%macro command 3
    mov ax, (%2 << 8) | %1   ; count, LBA
    mov bl, %3
    call issue
%endmacro
cli
xor ax, ax
mov ss, ax
mov sp, 0x7c00
mov ds, ax
mov es, ax
cld
mov di, 0x6000                ; buffer results until all transfers finish
mov dx, 0x3f6
mov al, 2                     ; mask IDE IRQs
out dx, al
command 1, 1, 0x20
call sector
call done
command 2, 3, 0x20
call sector
call sector
call sector
call done
command 0, 2, 0xc6            ; SET MULTIPLE MODE
call done
command 5, 3, 0xc4            ; READ MULTIPLE, two sectors then one
mov si, 512
call block_read
call sector
call done
command 128, 1, 0x20          ; first nonexistent LBA
call done
mov dx, 0x1f1
in al, dx
stosb
command 8, 1, 0x20
call sector
call done
command 9, 1, 0x20
mov si, 17                    ; interrupt a partially drained DRQ with SRST
call block_read
call done                     ; DRQ must still be set
mov dx, 0x3f6
mov al, 6
out dx, al
mov cx, 64
.delay:
    in al, dx
    loop .delay
mov al, 2
out dx, al
.wait_reset:
    in al, dx
    test al, 0x80
    loopnz .wait_reset
call done
mov dx, 0x1f1
in al, dx
stosb
command 10, 1, 0x20
call sector
call done
mov bl, 0x10
jmp finish

issue:
    mov bh, al
    mov bp, bx
    and bp, 0xff00            ; expected data word = LBA * 256 + index
    mov dx, 0x1f6
    mov al, 0xe0
    out dx, al
    mov dx, 0x1f2
    mov al, ah
    out dx, al
    inc dx
    mov al, bh
    out dx, al
    xor al, al
    inc dx
    out dx, al
    inc dx
    out dx, al
    mov dx, 0x1f7
    mov al, bl
    out dx, al
    ret

done:
    mov dx, 0x1f7
    in al, dx
    stosb
    ret

sector:
    mov si, 256
block_read:
    mov dx, 0x1f7
    xor ecx, ecx
    in al, dx
    stosb                     ; first status before any retry
.poll:
    test al, 0x80
    jz .ready
    inc ecx
    jz fail
    in al, dx
    jmp .poll
.ready:
    stosb
    mov eax, ecx
    stosd
    mov dx, 0x1f2
    in al, dx
    stosb
    inc dx
    in al, dx
    stosb
    mov dx, 0x1f0
.words:
    in ax, dx
    cmp ax, bp
    jne fail
    inc bp
    dec si
    jnz .words
    ret
fail:
    mov bl, 0x11
finish:
    mov si, 0x6000
.emit:
    lodsb
    out 0xe9, al
    cmp si, di
    jb .emit
    mov al, bl
    mov dx, 0xf4
    out dx, al
    hlt
times 510-($-$$) db 0
dw 0xaa55
"""


def test_ide_pio_read(tmp_path, record_property):
    if os.getenv("FDISBULL_REQUIRE_QEMU_SYNC_PIO") != "1":
        pytest.skip("Requires a producer with the opt-in IDE PIO property")
    qemu = os.getenv("FDISBULL_QEMU_DOS")
    assert qemu and Path(qemu).is_file(), "Select the candidate with FDISBULL_QEMU_DOS"
    record_property("producer_sha256", hashlib.sha256(Path(qemu).read_bytes()).hexdigest())
    nasm = os.getenv("NASM") or shutil.which("nasm")
    assert nasm, "NASM is required"
    (tmp_path / "boot.asm").write_text(BOOT, encoding="ascii")
    subprocess.run([nasm, "-f", "bin", "boot.asm", "-o", "boot.bin"],
                   cwd=tmp_path, check=True, timeout=10)
    boot = (tmp_path / "boot.bin").read_bytes()
    assert len(boot) == 512 and boot[-2:] == b"\x55\xaa"
    image = boot + b"".join(struct.pack("<H", i) for i in range(256, 128 * 256))
    record_property("disk_sha256", hashlib.sha256(image).hexdigest())
    firmware = os.getenv("FDISBULL_QEMU_DOS_FIRMWARE")
    for mode, option in [("default", ""), ("sync", ",x-fdisbull-sync-pio-read=on")]:
        disk = tmp_path / f"{mode}.raw"
        disk.write_bytes(image)
        args = [str(Path(qemu).resolve()), "-machine", "pc", "-smp", "1",
                "-accel", "tcg,thread=single", "-icount", "shift=7,align=off,sleep=off",
                "-rtc", "base=utc,clock=vm,driftfix=none", "-nic", "none",
                "-display", "none", "-serial", "none", "-monitor", "none",
                "-no-reboot", "-boot", "order=c", "-drive",
                f"if=none,id=disk0,format=raw,file={disk.name}",
                "-device", "ide-hd,bus=ide.0,unit=0,drive=disk0" + option,
                "-debugcon", f"file:{mode}.bin", "-device",
                "isa-debug-exit,iobase=0xf4,iosize=1"]
        if firmware:
            args += ["-L", firmware]
        with subprocess.Popen(args, cwd=tmp_path, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
            try:
                _, err = proc.communicate(timeout=20)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
        assert proc.poll() is not None
        record_property(mode + "_pid", proc.pid)
        report = tmp_path / f"{mode}.bin"
        data = report.read_bytes() if report.exists() else b""
        record_property(mode + "_report", data.hex())
        assert proc.returncode == 33, (mode, proc.returncode, err.decode(errors="replace"), data.hex())
        assert disk.read_bytes() == image
        record_property(mode + "_retries", str(verify(data, mode)))


def verify(data, mode):
    # One row per DRQ block. Literal bytes are status or error registers.
    expected = [
        (0, 2), 0x50,                             # single sector
        (2, 3), (1, 4), (0, 5), 0x50,            # READ SECTORS
        0x50, (1, 7), (0, 8), 0x50,              # SET MULTIPLE, READ MULTIPLE
        0x41, 0x04, (0, 9), 0x50,                # ABRT, recovery
        (0, 10), 0x58, 0x50, 0x01, (0, 11), 0x50,  # partial data, SRST, recovery
    ]
    report = io.BytesIO(data)
    retries = []
    for item in expected:
        if isinstance(item, int):
            assert report.read(1) == bytes([item]), (mode, report.tell(), data.hex())
            continue
        first, ready, polls, remaining, lba = struct.unpack("<BBIBB", report.read(8))
        assert ready == 0x58 and (remaining, lba) == item
        assert (first == 0x58 and polls == 0) or (first & 0x80 and polls > 0)
        if mode == "sync":
            assert first == 0x58 and polls == 0
        retries.append(polls)
    assert not report.read()
    return retries
