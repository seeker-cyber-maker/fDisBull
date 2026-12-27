# DOSBox-X console idle checkpoint candidate

This optional bridge patch is for paired QEMU work. Select the new executable
explicitly. Leave the installed backend and older saved states bound to their
original producer.

## Why the original comparison failed

The old console polling loop runs INT 28h through `CALLBACK_RunRealInt` and
remembers the caller's CS and IP in C++ locals. Saving the guest at the idle
IRET saves a return to the synthetic STOP callback. A fresh process does not
have that C++ continuation. In the retained ATTT comparison, the display
changed from 80 to 40 columns between immediate restore and the win. The
earlier [instruction trace](../../docs/DOS_QEMU_HANDOFF.md) also found
divergence after resuming without input.

The candidate uses bytes 15–26 of the 32-byte INT 21h callback slot. A direct
real-mode single-character read with an empty console pushes AX, peeks with
INT 16h/AH=11h and idles with INT 28h only if needed. The interrupt now
returns to POP AX inside the same slot. A jump returns to the callback at +1.
The original service handles available input. Every iteration rechecks the
vectors, call site, memory mode and actual built-in console and cache before
entering the guest wait. The idle decision itself avoids nested BIOS calls.

This applies only to a debug-agent session, a standard EGA/VGA real-mode
16-bit caller issuing INT 21h/AH=07h or 08h, and the DOS idle API enabled.
Changed vectors, a pending break, INT 23h handling, HMA DOS, buffered input
and redirected files bypass the new wait. The original DOS handler enters
after the wait, so its intermediate saved PSP registers, flags and timing
are not claimed identical. This does not serialize arbitrary C++ callbacks,
qualify all INT 16h or INT 21h boundaries, repair historical saves or
establish compatibility with other architectures and drivers.

## Rebuild

Use a private, clean copy of upstream DOSBox-X
`029bd65c5dcc7cdc7f2e14e35278620d9707d969`. The existing selected-process
bridge is also required for a cold guest exit. Check the exact preimages,
bridge hashes, patch and postimages in [source-manifest.json](source-manifest.json).
Start at the fDisBull repository and set `SRC` to that clean DOSBox-X source
directory and `WORK` to a fresh private output directory.

```sh
set -eu
root="$PWD"
proof="$root/docs/evidence/dosbox-cold-parent-psp-candidate-2026-12-01"
delta="$root/native/dosbox-console-wait"
git show 011f1b8cb281edda208026aee9cdb238b800b2d7:experimental/dosbox-x/headless-agent.patch > "$WORK/release.patch"
patch -s -o "$WORK/bridge.patch" "$WORK/release.patch" < "$proof/release-to-candidate.patch-text.diff"
cd "$SRC"
patch -s -p1 < "$WORK/bridge.patch"
patch -s -p1 < "$proof/built-tree-delta.patch"
git apply --check "$delta/dosbox-x-029bd65c-console-wait.patch"
git apply "$delta/dosbox-x-029bd65c-console-wait.patch"
./autogen.sh
./configure --enable-sdl2 --enable-debug=heavy --enable-dosbox_agent --enable-agent-zstd --disable-avcodec --disable-libslirp --disable-libfluidsynth
make -j2
shasum -a 256 src/dosbox-x
```

The local build used the bundled source companion and a byte-identical
regenerated bridge. The two bridge deltas reproduce all 37 previously
verified overlay files. The console patch changes four other files. A
separate application of that patch matched all four compiled postimages.
Compiler and dependency versions may change the executable digest.

## Exercise

Set `FDISBULL_DOSBOX` to the new binary in a private test environment.
Require `FDISBULL_REQUIRE_DOSBOX_CONSOLE_WAIT=1` and
`FDISBULL_REQUIRE_COLD_DOS_GUEST_EXIT_IDENTITY=1`. Run
`tests/test_dosbox_console_wait_native.py` and `tests/test_dos_guest_exit.py`.
The console tests inspect the live IVT and saved return addresses for
both services. They require a hot and cold key to produce different
expected exit codes. They also exercise redirection, an extended key's
cached scan code and a guest-installed INT 28h handler.

For the paired gate use the QEMU DOS/clock profile, qemu-img, FreeDOS
boot and runtime inputs and the normal VM guard. Require the native DOS,
core control, paired COM checkpoint and cold COM exit flags. Set pytest
`--maxfail=1` and run the four selections recorded in the
[local results](../../docs/evidence/dosbox-console-wait-2026-12-11/verification.json).
The original comparison checks the same text observations and game state
through win, reload, replay, reset and normal exit on both backends. It
does not compare frame timing or require identical rendered pixels.

## Optional echoed input on the layers build

Five Dice uses the DOS echoed character service AH=01h. At the console
idle IRET, a fresh process cannot recover the host callback stack of the
earlier build. [The echo extension](echo-manifest.json) admits this service
through the existing guarded wait. It preserves the original DOS handler
for the actual read, Ctrl+C checks and stdout echo.

Start from a clean copy of the pinned upstream source. Use the **layers**
bridge with process identity and VGA handler IDs, then apply the two console
changes in this order. Set `root` to the absolute fDisBull checkout path.

```sh
git apply "$root/experimental/dosbox-x/layers/headless-agent.patch"
delta="$root/native/dosbox-console-wait"
git apply "$delta/dosbox-x-029bd65c-console-wait.patch"
git apply "$delta/dosbox-x-029bd65c-echo-read.patch"
```

Check the input and resulting digests at each stage. The first console
delta's four file preimages match the layers tree. The echo extension
changes only `src/dos/dos.cpp`. Build a separate executable from this tree.
Do not combine the stable and layers bridge patches.

Select that build with `FDISBULL_DOSBOX` for the `direct-restore-legacy`
and `fallback-paired` sets. The direct checks verify a single echo and
the returned character after a same-process or fresh-process load. They
also require correct redirected and extended keys, unchanged guest idle
vectors, the original Five Dice score and exit after a guest-stack return,
and the original Snake display on a recipient still in text mode.
Checkpoints created with a host-only return retain that limitation. Keep
each state bound to the binary that wrote it.

## Separate live WAV option for the audio comparison

The console change does not modify recording. For a separate comparison
build, apply [the wave delta](dosbox-x-029bd65c-wave-blocks.patch) to
the source prepared above, before building. Check the preimage and
postimage in [wave-manifest.json](wave-manifest.json).

```sh
git apply --check "$delta/dosbox-x-029bd65c-wave-blocks.patch"
git apply "$delta/dosbox-x-029bd65c-wave-blocks.patch"
shasum -a 256 src/hardware/hardware.cpp
```

The original writer stages 16,384 stereo frames before exposing a block in
the live file. At 48 kHz that can hide about 341 ms at an endpoint. In a
debug agent session this option writes each mixer block through the same
RIFF writer. A short write stops recording. Ordinary non-agent capture and
final WAV header handling are unchanged. Additional I/O can affect timing.
A live extent is a file observation, without a speaker or playback guarantee.

Use the separate build for `tests/test_doom_dosbox_quit_capture_native.py`
and the paired `tests/test_doom_paired_exit_audio_native.py`. Both tests
need the original private inputs. The paired test also needs QEMU under
the normal VM guard. Use the measured live end of each audio window and
exclude the post-window capture tail. A failed correlation remains a failed
gate even if a wider diagnostic search finds a match later in the file.
