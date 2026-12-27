# Temporal code layers backend

The current candidate includes the same [ordinary-pause clock
correction](../../../docs/DOS_PAUSE_QUIESCENCE_FIX.md) as the stable patch.
An agent stop now returns from the normal loop before further PIC/timer work;
continue, runwatch and both frame-step boundaries keep their existing paths.
The patch retains the console and protected-mode shutdown fixes.
A clean replay verified all 40 resulting source files.
Native qualification requires a fresh build; prior executable/state identities
remain bound to their historical source and evidence.

## VGA memory in saved states

The debugger build keeps VGA page handler IDs 3 through 10 and adds IDs 11
through 15 for the chained VGA, slow mapped and fast unchained handlers.
The memory table keeps its original length. Other builds keep their previous
table when either the debugger or the agent is disabled.

An old checkpoint that stored 0xff for a VGA page lacks the handler identity.
Loading it retains the receiving machine's handler on pages 0xa0 through 0xff.
The new table cannot recover that missing information. Older builds also
lack entries for IDs 11 through 15. Keep each checkpoint with its exact
producing executable. The project checks the executable hash before loading.
Create a fresh checkpoint with the candidate to test the new IDs.

## DOS process identity across checkpoint restores

On save, the bridge returns the program segment prefix (PSP) of the selected
DOS process and the state SHA-256 when both are available. On load, it checks
the state bytes before and after restoration and verifies that the selected
process is current or a validated ancestor. A restore without identity leaves
process-exit tracking disabled. A failed native load or rejected restored
identity retires the session. Use only metadata from a compatible fDisBull
project. The hash identifies the state bytes and cannot authenticate metadata.

A protected program can remap the low addresses used by DOS. During a
paged restore the bridge reads the DOS current PSP, memory control blocks
and PSP parent links from conventional physical RAM. It verifies the
signatures and ownership along the chain without changing guest paging.
The display name stays unchanged. This path requires built-in DOS, the
same selected real-mode launch, and 32-bit protected code and stack at
privilege level zero. An unsupported layout cannot establish ownership.

Loading a state still clears active code layers. The project restores its own
layer settings separately. The timing interface is unchanged. To qualify a
rebuilt layers executable, set `FDISBULL_DOSBOX` to its absolute path and run
the strict identity suite from the repository root.

    FDISBULL_REQUIRE_COLD_DOS_GUEST_EXIT_IDENTITY=1 python -B -m pytest -q --require-native --maxfail=1 tests/test_dos_guest_exit.py

The [optional console changes](../../../native/dosbox-console-wait/README.md#optional-echoed-input-on-the-layers-build)
also keep selected real-mode DOS idle returns on the guest stack. They
are separate from this 40-file layers patch. Use the combined build for
the direct restore and game fallback checks.

## Earlier changes

The current 0.19 development patch also includes the
[callback-safe continuation fix](../../../docs/DOS_CONTINUE_CALLBACK_FIX.md).
The normal emulator loop dispatches the pending BIOS callback when an agent
continues from its instruction boundary. No keyboard hold duration or scene
predicate was changed to hide the failure. Old native state archives remain
bound to their recorded backend identity; the previous executables remain
necessary when those exact identities are required.

The current complete patch adds `video.probe` for sparse native RGB samples,
with frame/mode metadata and no PNG payload. The shared persistent scene model
and named input are described in [SCENE_FRAMEWORK.md](../../../docs/SCENE_FRAMEWORK.md).
Previously delivered binaries do not gain this capability without a rebuild.

The current complete patch also fixes native ZIP CRC corruption from empty
buffer writes. `zip_ostreambuf::xsputn()` returns immediately for zero bytes,
so an unallocated optional VGA scanline buffer cannot call
`crc32(previous_crc, NULL, 0)` and reset the running checksum. CRC verification
remains enabled. The native regression uses the real adapter and minizip to
check stored and deflated archives and reject an intentionally corrupted
payload. Set `FDISBULL_DOSBOX_SOURCE` to the patched checkout and run
`python -m pytest -q tests/test_dosbox_zip_stream.py` from the fDisBull repository.

Earlier published backend identities and delivery receipts remain historical.
The manifest distinguishes the initial Mac executable from subsequent patched
source. New native checkpoints require the corrected backend's exact identity;
an old corrupt archive is not repaired or silently accepted.

The Linux x86-64 statefix1 build passed 52 native checks with CPython 3.13.5.
Its copied offline kit passed 51 checks plus 6 repeated original-case checks,
without failures or skips. See the [CRC correction and delivery record](../../../docs/LINUX_STATE_CRC_FIX.md).

## Initial layers implementation — 0.11.0

This optional backend adds guarded instruction-fetch overlays for the fDisBull 0.11.0 code-layer API. The published 0.10.0 backend patch, binary identity, releases and local deliveries remain unchanged in the parent directory and delivery storage. Earlier receipts retain the identity of the initial development build; the current complete patch includes the ZIP fix described above.

`headless-agent.patch` is a **complete patch** against DOSBox-X baseline `029bd65c5dcc7cdc7f2e14e35278620d9707d969`. Apply it to a pristine checkout of that commit. Do not apply the parent 0.10.0 patch first. The source manifest records every resulting changed file and the tested local binary hash; selected pristine baseline files were replayed independently and all resulting hashes compared.

The candidate patch also reports selected DOS process completion after kernel
cleanup. Its 33 resulting source-file hashes were replayed independently; see
[DOS termination verification](../../../docs/VERIFICATION-DOS-TERMINATION.md)
for the cloud rerun and the distinct resident-program and session-cleanup cases.

```bash
git checkout 029bd65c5dcc7cdc7f2e14e35278620d9707d969
git apply /absolute/path/to/layers/headless-agent.patch
./autogen.sh
./configure --enable-sdl2 --enable-debug=heavy --enable-dosbox_agent \
  --disable-avcodec --disable-libslirp --disable-libfluidsynth
make -j6
```

Build prerequisites and upstream GPL notices are described in the [parent backend documentation](../README.md) and [COPYING](../COPYING). The initial local build was macOS ARM64 and used the existing host libraries. New native checkpoints require this exact compatible backend identity; older 0.10.0 machine states cannot be assumed portable.

The new capability is `code_layers: normal_core_real_mode_guarded_fetch_v1`. `layers.configure` atomically preflights and applies conventional-RAM edits plus a sparse guarded execution view while stopped. `memory.read` supports explicit `view: ram|execute`, an overlay validity flag, and a generation counter. Instruction byte, word and dword fetches plus prefix inspection use the sparse execution map. Guest data access continues to use physical RAM.

Before decoding, the normal core checks execution guards in the next 15-byte window. Stale bytes pause the target with `layer_conflict`. The scope is 16-bit real-mode code on the normal core; operand-size-prefixed instructions are supported. Non-heavy builds report no layer capability. Execution overlay maps are process/session controls, cleared when starting a target or restoring native machine state; fDisBull restores the corresponding layer metadata after a compatible checkpoint load.

Trace events retain both RAM and execution byte windows plus their layer generation. The backend disassembly string retains the RAM view and explicitly labels it. fDisBull's primary trace instruction is decoded from the execution bytes, while preserving the native RAM disassembly separately.

The Python foreground owner implements bounded breakpoint actions through paused RPC dispatch. They are not an in-core action scheduler. There are no extra guest RAM bytes for execution overlays, but host lookup/guard/IPC costs and changes to guest timing remain possible. See [code-layer semantics and API](../../../docs/CODE_LAYERS.md).

The development executable is a local build artifact under `.recovery/2026-10-23/dosbox-layers/src/dosbox-x`; it is excluded from Git and Python distribution packages.
