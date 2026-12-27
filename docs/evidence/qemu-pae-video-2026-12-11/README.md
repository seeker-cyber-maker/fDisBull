# Low-memory PAE and restored video on one QEMU image

On 2026-12-11 (local time), the macOS arm64 candidate from the
[video restore run](../qemu-restore-video-candidate-2026-12-02/verification.json)
passed the eight video-frame tests on base `3aeeba58` but failed
`test_native_large_and_pae_remap_cold_restore[pae-4k]` with
`Unsupported PAE PDPTE reserved bits`. The executable stayed identical
throughout qualification. The default backend and runtime pin are unchanged.

## Physical observation before admission

Run the native PDPT test with the candidate selected as `FDISBULL_QEMU_DOS`,
the usual private DOS boot image, firmware, mcopy and NASM. It uses the
authored remap guest without binding a source or calling the host page walker.
The first stop precedes MOV CR0,EAX. The second follows that instruction
and JMP SHORT +0, which fetches under paging. Neither instruction stores
to RAM. A preliminary stop immediately before the jump still saw the
initial value, so toggling PG alone did not demonstrate the transition.

Both 4 KiB and 2 MiB runs read the same 32 physical bytes at CR3
`0x300000` except for bit 5 of slot zero. The low entry changed from
`0x301001` to `0x301021` and stayed there at the LDT code entry.
The other three entries stayed zero. This establishes an observed TCG
behavior for this executable under the fixture, without treating bit 5
as architecturally available on other machines.

## Scope and reproduction

Only this exact additional hash can use the PDPTE bit 5 exception on a
profile without a high RAM bank. The general image set, PSE-36 policy and
other reserved bits stay unchanged. Historical capture and tracking
manifests receive no new image allowance.

For the combined run, select the same hash for `FDISBULL_QEMU_CLOCK` and
`FDISBULL_QEMU_DOS`, enable both REQUIRE flags, and supply
`FDISBULL_QEMU_IMG` and the retained `FDISBULL_DOSBOX` reference. Run
the following under the local VM guard when applicable.

```sh
python -m pytest -q -rs -o junit_family=legacy --junitxml=private-results.xml \
  tests/test_qemu_le_remap_tracking_native.py \
  tests/test_qemu_le_pae_accessed_native.py \
  tests/test_qemu_video_frame_native.py
```

The paired legacy comparison checks control flow, relative ESI progress
and target bytes. The legacy reference does not independently execute
PAE. Video restore checks that the old process exits, the previous
token cannot export a frame, and a fresh frame matches authored RGB.
These results cover authored fixtures only. No high-memory, complete
runtime, timing parity, or game qualification follows.

The [sanitized receipt](verification.json) records exact image and source
hashes, both transitions, physical remaps and counts. The combined run
passed 16 cases with the optional separate DOSBox-X candidate skipped.
Host coverage passed 78 cases using the two LE translation files, the
four paged LE capture, tracking, trace replay and observation files,
and `test_qemu_dos_le_checkpoint.py`.
