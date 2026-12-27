# Opt-in synchronous IDE PIO reads for DOS checkpoints

The `sync-pio` profile holds the single virtual CPU at an IDE programmed-I/O
read until the ordinary buffered request completes. This removes one source of
variation in instruction-counted DOS runs. A guest polling the status register
can otherwise spend a different number of instructions waiting for the same
sector after reopening a checkpoint in a fresh process.

## Scope and activation

The profile is off by default. The public debugger accepts
`qemu_disk_read_profile="sync-pio"` in Python and JSON, or
`--qemu-disk-read-profile sync-pio` with the CLI. Select `qemu-dos`, a COM or
MZ project, `qemu_clock="virtual"`, the matching firmware directory, an IDE
boot disk and the checkpoint tool. A prepared DOS directory workspace also
provides an IDE disk. The DOS debugger adapter for IDA accepts the same
`--qemu-disk-read-profile sync-pio` launch option with the virtual clock,
firmware and checkpoint tool. For other backends omit that option.
The loader requests
`ide-hd,drive=disk0,x-fdisbull-sync-pio-read=on` on both launch and replacement.
An older producer that lacks the property fails startup. The launcher never
retries with another policy.

The device requires legacy PIIX3 or PIIX4 IDE, exactly one CPU including the
maximum, fixed icount shift 7 with sleep and alignment off, replay off and the
main AIO context. The switch affects PIO reads only. The controller retains its
ordinary range checks, request buffer, accounting, callback, error handling
and reset path. DMA, writes, flushes and ATAPI keep their existing behavior.
While waiting, QEMU can run other main-context AIO work. A stalled backing
device can stall the vCPU. Keep independent host time limits and retain the
original producer for earlier saves.

Only an explicitly selected profile adds `disk_read_profile` to the machine
identity. Legacy saves keep the old shape. The producer digest still matters.
Both the DOS process and full machine loaders compare identities before
replacement. Use the same executable and profile at capture and restore.

## Finding the mode after reopening a project

For new process and owned-machine saves, the artifact listing includes
`metadata.disk_read_profile` when selected. To choose a launch option, call
`project.debug_state_info(artifact)` and read the top-level `disk_read_profile`.
Inspection verifies the archive and derives this field from the saved machine
configuration, including for earlier saves whose listing omitted it. Inspection
does not rewrite the project. A conflicting listing fails inspection and restore.
An absent field in the verified report means to omit the launch option.

For a live DOS process, `agent.capabilities` exposes the selected mode in
`checkpoints.disk_read_profile`. Local `state.save` and `state.load` replies
and successful direct restore results expose it at the top level. All these
fields are omitted in default mode. A hint does not replace the archive digest,
producer identity, other matching launch options or the current session ID.

## Apply to the matching source

This is an incremental delta for the project's extended QEMU 10.0.13 tree
with the clock extension and segment-access changes. Start in a **disposable**
copy. Set `DELTA` to the absolute directory containing this file. Verify all
five preimages, the patch and the resulting files.

```sh
python3 - "$DELTA" <<'PY'
import hashlib, json, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
manifest = json.loads((root / 'manifest.json').read_text())
def check(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f'Unexpected file identity: {path}')
patch = root / manifest['patch']['path']
check(patch, manifest['patch']['sha256'])
for item in manifest['files']:
    check(pathlib.Path(item['path']), item['pre_sha256'])
subprocess.run(['git', 'apply', '--check', str(patch)], check=True)
subprocess.run(['git', 'apply', str(patch)], check=True)
for item in manifest['files']:
    check(pathlib.Path(item['path']), item['post_sha256'])
PY
```

Use a fresh out-of-tree build and the same x86_64-softmmu target, TCG and
plugins as the base producer. To reverse the delta in a matching disposable
postimage use `git apply --reverse "$DELTA/sync-pio-read.patch"` and compare
all five preimages. Nothing in this directory installs a binary or changes
the default runtime.

## Independent checks

From the fDisBull checkout, set `FDISBULL_QEMU_DOS` to the candidate and
`FDISBULL_QEMU_DOS_FIRMWARE` to its matching firmware directory. Run with
temporary output outside the repository. The disk test needs NASM. The
cross-profile check additionally needs `FDISBULL_QEMU_DOS_BOOT_IMAGE`,
`FDISBULL_QEMU_DOS_MCOPY` and `FDISBULL_QEMU_IMG`. The game check also needs
the existing hash-pinned private directory in `FDISBULL_DOOM_LE_SOURCE`.

```sh
python -m pytest -q tests/test_qemu_disk_read_profile.py tests/test_doom_native_inputs.py
FDISBULL_REQUIRE_QEMU_SYNC_PIO=1 python -m pytest -q tests/test_qemu_ide_pio_native.py
FDISBULL_REQUIRE_QEMU_SYNC_PIO_CHECKPOINT=1 python -m pytest -q tests/test_qemu_ide_pio_checkpoint_native.py
FDISBULL_REQUIRE_DOOM_E1M1_FRESH_CHECKPOINT=1 FDISBULL_REQUIRE_DOOM_SYNC_PIO=1 \
  python -m pytest -q tests/test_doom_e1m1_qemu_checkpoint_fresh_process_native.py::test_original_doom_sync_pio_exact_reopen
```

The authored disk checks data, remaining count, next sector, read-multiple
boundaries, error recovery and a software reset partway through a transfer.
The game tests preserve the original one-shot input and uninterrupted 700 ms
budget. Both save points additionally require the same CPU, stack sample,
frame, clock and ammunition after the shot and zero CPU or timing differences
at every shared game tick. No check here establishes cycle accuracy, all-device
determinism, or DOSBox-X retirement eligibility.
