# Offline QEMU DOS client

Use this local client to install fDisBull, its shared core, the standalone Player,
Z3 and the DOS screenshot dependencies on a matching POSIX host. A Python interpreter
with venv and ensurepip is required. The client installs from a single file
without a package index or a DOSBox-X installation.

The archive contains the Python entry point, a manifest, hash-locked local
requirements and nine wheels. Provision the patched QEMU executable, firmware,
qemu-img, mcopy and FreeDOS separately. Keep the legacy Linux kit and its
source and license companions for the environments they support. This client
does not convey native distribution rights or replace those companions.

## Build the archive

Start with a trusted clean build and the `fdisbull-package-payloads-2` receipt
from `scripts/check_package_payloads.py`. Run the builder from the source
distribution or checkout so it can use `scripts/ci/package_contract.py`.
It validates the five artifact records and verifies the three local wheels
against their recorded names, sizes, SHA-256 digests and package metadata.
For release 0.35.0, the application and Player are both 0.35.0 and the
application requires exactly `fdisbull-core==0.1.0.dev7`. Put all three wheels
in `$ARTIFACTS`. A historical version 1 receipt cannot identify the shared core.

Select wheelhouses for this Python version, ABI, OS and architecture. Include
exactly one matching wheel each for capstone, iced-x86, lief, Pillow, z3-solver
and zstandard across all wheelhouses. Only these six dependencies come from
wheelhouses. The following commands use absolute paths in environment variables.

```sh
python3 -I scripts/qemu_dos_offline.py build \
  --artifacts "$ARTIFACTS" --payloads "$PAYLOADS" \
  --wheelhouse "$CORE_WHEELS" --wheelhouse "$PROOF_WHEELS" \
  --output "$OUT/client.pyz"
```

The builder refuses an existing output. The JSON response identifies the
package source commit, the host target and the archive SHA-256. Compare this
digest against the trusted build record before running the archive on the
destination. The archive contains executable Python. Its internal checks
catch inconsistent inputs and do not authenticate a copy from an unknown source.

## Install without starting a guest

```sh
python3 -I "$OUT/client.pyz" install "$OUT/client-env"
"$OUT/client-env/bin/python3" -I "$OUT/client.pyz" check
"$OUT/client-env/bin/fdisbull" dos-migration --surface remote-tool-consumers
```

Use a new environment directory. Pip installs the local wheel paths with
`--no-index --no-deps --require-hashes` and runs its dependency check.
The installation check compares application, shared core and Player package
members to their wheel bytes and checks all nine distribution origins and
versions. It confirms that the application uses the installed shared memory
search implementation, asks Z3 for an 8-bit counterexample and an equivalence,
then verifies automatic save and resume of one Player action. An interrupted
install may leave a partial private environment. Choose a new destination
for a fresh attempt.

## Check installed selection before running a guest

For the local [QEMU default candidate](DOS_QEMU_DEFAULT_CANDIDATE.md),
use `--candidate` as shown below. The check requires the intact parent
inventory, the separate candidate decisions and zero open operations,
groups or campaigns. It checks the reviewed source and decision identities,
the timing comparison and the explicit recovery choices. It refuses an
incomplete installation. The regular DOSBox-X release validator remains
separate and rejects the local candidate.

Use this check for the reviewed 0.35 client on a matching host. Use the
source scripts from the same build, the ZIP application's SHA-256 from the
trusted builder and the full 40-character source commit. Choose an existing
private working directory outside Git. The check removes its temporary
projects on exit.

```sh
"$OUT/client-env/bin/python3" -I -B scripts/verify_qemu_dos_install.py --candidate \
  --client "$OUT/client.pyz" --archive-sha256 "$CLIENT_SHA256" \
  --commit "$COMMIT" --work-dir "$OUT"
```

The check compares the installed files with the three application wheels,
checks CLI and Python agreement and requires all 145 scoped operations and
seven campaigns. It creates original COM and MZ projects with no emulator
binary. The implicit QEMU route must refuse
missing or unconfigured executables before launch. Explicit DOSBox-X must
reject an unterminated argument. The bridge needs its kernel and initramfs.
Explicit native DOS accepts the raw tail but must refuse missing FreeDOS.
None of these refusals may leave a persisted run.

The report says `runtime_validation=not_run`. Run the separate exercise
below to verify the actual guest. Keep the regular kit and the chat kit on
their explicit `dosbox` launchers for their existing acceptance tests.
The installed check permits no change to the default or removal policy.

## Exercise the installed runtime

This step launches virtual machines. Use the host's normal VM supervisor.
Use a prepared FreeDOS runtime component directory and a QEMU build supporting
the pipe transport, native pending events, DOS process checkpoints, virtual
clock, frame key input and precise VGA. Choose a new private exercise output
directory outside Git. It will hold the reopened project's objects. If
`TMPDIR` sits inside a checkout, the core and FreeDOS doctor checks create
separate temporary object directories inside the selected doctor output.
Both are removed after the checks, including on exceptions. The checks
leave the caller's regular target store alone.
The check limits executable lookup and removes inherited emulator selectors
in its process. It does not change the shared installation or the default backend.

```sh
"$OUT/client-env/bin/python3" -I "$OUT/client.pyz" exercise \
  --executable "$QEMU" --qemu-firmware "$FIRMWARE" \
  --qemu-checkpoint-tool "$QEMU_IMG" --dos-mcopy "$MCOPY" \
  --freedos-runtime "$FREEDOS" --output "$OUT/guest"
```

1. The installed doctor opens an authored file, reads `AB`, saves, continues
   and reopens the project without the input folder. Both continuations must
   obtain `ABCD` and exit with code 37.
2. The authored `KEY.EXE` stops before BIOS input. The original branch reads
   `a` as bytes `61 1e` and draws a red 320 by 200 VGA raster. The restored
   branch must have an empty result word, read `b` as `62 30`, draw green and
   exit with code 37 on Escape.
3. The client reopens the project and exports the PNGs through the public
   artifact API. Each decoded pixel buffer must match all 64,000 expected
   RGB pixels. This checks a completed source raster. It makes no inference
   about an arbitrary game's rendering loop.

Read `guest/result.json`, `guest/a.png` and `guest/b.png` locally. The project,
private object store, guest files and doctor receipt can include runtime paths
and checkpoint data. Keep the entire working directory private. Failure stops
the check at the first disagreement. No implicit fallback or action retry occurs.

## Repeat the acceptance checks

The migration plan lists `offline-client-host` and `offline-client-native`.
The host set checks packaging, refusal cases and byte identity against
[the authored NASM source](../src/fdisbull/dos_guest/offline_keys.asm).
The native set also needs `FDISBULL_OFFLINE_ARTIFACTS`,
`FDISBULL_OFFLINE_PAYLOADS`, and a host path list in
`FDISBULL_OFFLINE_WHEELHOUSES` alongside the guest doctor profile.
It builds and installs the actual client in a fresh directory before exercising
the two programs. Set `FDISBULL_REQUIRE_QEMU_OFFLINE=1` to fail on missing inputs.
Independent delivery qualification remains open for other hosts and external
desktop applications.
