# Paired large MZ process check

The authored 80 KiB MZ in
[`test_qemu_mz_process_paired_native.py`](../tests/test_qemu_mz_process_paired_native.py)
runs first under DOSBox-X and then under FreeDOS on QEMU. Each backend gets
its own project and identical executable bytes. The test derives the load
segment from live CS and the file header. It reverses three disjoint
relocations, including a wrapping word at module offsets `FFFFh–10000h`,
and compares all 81,920 bytes against the file.

Two additional EXEs declare a complete last sector (zero encoded bytes)
or a 51-byte last sector. Their modules are 81,856 and 81,907 bytes.
Each file has a 19-byte suffix outside the declared executable. Each
relocation table names the same crossing word twice, so the loader must
add the load segment twice with 16-bit wrap. The static file mapping must stop at the
declared end, and QEMU must publish exactly that length as its live range.
The test checks the reported entry and allocation against the stopped CPU
and the DOS memory block. It checks that the stack word below SP
fits in the owning memory block and lies beyond the file-backed image.
The whole input, including the suffix, must remain unchanged. No assertion
is made about unused allocation bytes or executing an overlay.

The guest stores `BEEFh` at module offset `10070h`, clears BX and calls
`INT 21h/AH=62h`. At the next instruction the test checks the entire module
again, allowing only that store. BX must match entry DS and ES, the PSP
with its `INT 20h` stub, the memory block owner and the terminating PSP.
DOSBox-X reports a nonresident exit request with code 42. QEMU must also
observe normal completion with code 42 while its machine is still stopped.
The test checks both emulator processes on close and verifies the executable
copies and original boot image remain unchanged.

Supply `FDISBULL_DOSBOX`, `FDISBULL_QEMU_DOS`, `FDISBULL_QEMU_DOS_BOOT_IMAGE`,
`FDISBULL_QEMU_DOS_MCOPY` and, if needed, `FDISBULL_QEMU_DOS_FIRMWARE`.
Run the native cases serially under the host's VM admission procedure.

```sh
FDISBULL_REQUIRE_QEMU_MZ_PAIRED=1 FDISBULL_REQUIRE_QEMU_DOS_OS=1 \
  python3 -m pytest -x tests/test_qemu_mz_process_paired_native.py -k test_paired
```

The host-only `-k oracle` cases check the static images, deliberately
damaged bytes, missing relocations, truncated tails and accidental inclusion
of the suffix. Only the paired cases exercise DOS process control. Absolute
load segments can differ between engines.

In the 2026-12-11 run of the original 81,920-byte case, DOSBox-X used PSP `0814h` and load segment `0824h`.
FreeDOS on QEMU used PSP `2340h` and load segment `2350h`. Both normalized
images matched at both stops and both exits reported 42. These segment values
describe that run only. The source SHA-256 was
`b84eb1fb221a0bd3af80da91854ac33b86d1e54c61ba19cdba3a7d337caf2110`.
