# Paired large MZ process check

The authored 80 KiB MZ in
[`test_qemu_mz_process_paired_native.py`](../tests/test_qemu_mz_process_paired_native.py)
runs first under DOSBox-X and then under FreeDOS on QEMU. Each backend gets
its own project and identical executable bytes. The test derives the load
segment from live CS and the file header. It reverses three disjoint
relocations, including a wrapping word at module offsets `FFFFh–10000h`,
and compares all 81,920 bytes against the file.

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
Run the native case serially under the host's VM admission procedure.

```sh
FDISBULL_REQUIRE_QEMU_MZ_PAIRED=1 FDISBULL_REQUIRE_QEMU_DOS_OS=1 \
  python3 -m pytest -x tests/test_qemu_mz_process_paired_native.py::test_paired_large_mz_process
```

The host-only `-k oracle` case checks the static image and injects byte errors.
Only the native case exercises DOS process control. This comparison allows
different absolute load segments and covers one ordinary real-mode executable.

In the 2026-12-11 run, DOSBox-X used PSP `0814h` and load segment `0824h`.
FreeDOS on QEMU used PSP `2340h` and load segment `2350h`. Both normalized
images matched at both stops and both exits reported 42. These segment values
describe that run only. The source SHA-256 was
`b84eb1fb221a0bd3af80da91854ac33b86d1e54c61ba19cdba3a7d337caf2110`.
