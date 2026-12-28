# Local QEMU default for new DOS launches

This branch evaluates one change to new, original COM and MZ projects. When
the caller omits the backend, the debugger selects `qemu-dos`. The same
selection applies to Python, `debug-launch`, `fdisbull debug`, `fdisbull-dos
debug` and the Z controller. Existing installations keep their own selection.
Run `fdisbull dos-migration` with the executable you intend to use.

## Start a new session

Use a separate environment built from this branch and a private directory
containing your program and its DOS files. Keep the project database,
target store and emulator inputs outside that directory. The workspace
captures the directory into a private guest disk. Omit `--game-dir` on
`debug` only when the startup directory is the intended workspace. Z still
requires the directory and a trusted action module.

```sh
export FDISBULL_QEMU_DOS=/absolute/path/to/qemu-system-x86_64
export FDISBULL_QEMU_DOS_FIRMWARE=/absolute/path/to/pc-bios
export FDISBULL_QEMU_DOS_MCOPY=/absolute/path/to/mcopy
export FDISBULL_FREEDOS_RUNTIME=/absolute/path/to/freedos-component
fdisbull debug "$PROJECT" --game-dir "$GAME" --dos-arguments '  /X  CAFÉ '
```

The program receives the quoted string's contents as an exact CP437 command
tail. The first reply identifies the run. Check `mapping.backend`,
`mapping.backend_selection`, `mapping.runtime_inputs.qemu_image.sha256` and
`process.command_tail.hex`. In a JSON server started with
`fdisbull serve --project "$PROJECT"`, the equivalent request is

```json
{"id":"start","method":"debug-launch","params":{"game_dir":"/private/game","dos_arguments":"  /X  CAFÉ "}}
```

The Python entry points are `project.debugger(game_dir=game)` and
`fdisbull.dos_session.open_session(project, game_dir=game)`. An explicit
`dos_boot_image` uses a supplied DOS system disk. It bypasses the configured
FreeDOS component. Passing both disk and component as arguments is an error.
No ambient test boot image is selected. Use the [data CD guide](DOS_QEMU_DATA_CD.md)
for a prepared image with a separate D: drive.

## Inputs and recovery

| Input | Rule for an omitted backend |
| --- | --- |
| QEMU | Supply an absolute `--executable` path or configure `FDISBULL_QEMU_DOS`. If both are supplied, the resolved paths must agree. |
| Firmware and copy utility | Use the environment above or absolute `--qemu-firmware` and `--dos-mcopy` paths. Keep the `mcopy` name for multicall links. |
| System disk | Use a validated `--freedos-runtime` component or `--dos-boot-image`. |
| Clock and transport | Default to pipe transport and the standard clock. Z uses the virtual clock. |
| Checkpoints | Supply `--qemu-checkpoint-tool` explicitly for checkpoint sessions. Use the standard or virtual clock. |

The local default admits these two direct executables from the reviewed
`core-control` inputs. It checks the file before any probe and the live
process after startup, including replacement owners during restore.

| Host in the review | SHA-256 |
| --- | --- |
| macOS arm64 | `77f3e5f43e48209c37d16ca7662aac93b44f942196b0e7c106fef4d13ec38aee` |
| Linux arm64 | `5e1b501e61c1110d63713deffabad38db6d6f4857a7f9d29e9f9d0e9eeccecdc` |

Missing or mismatched inputs stop the request. There is no automatic retry.
For a different native producer or a wrapper use `--backend qemu-dos`
with its explicit executable and existing native options. For DOSBox-X use

```sh
fdisbull debug "$PROJECT" --backend dosbox --executable "$FDISBULL_DOSBOX" --game-dir "$GAME"
fdisbull-dos debug "$PROJECT" --backend dosbox --executable "$FDISBULL_DOSBOX" --game-dir "$GAME" --argument=-p
```

Pass `backend='dosbox'` in Python. Legacy token lists and the DOSBox CD mount
profile require that selection. A DOSBox-X state fork with no selector keeps
its recorded producer. Old DOSBox ZIPs without a format or producer tag
keep the DOSBox-X route. Unrecognized tags stop before a new default
session can start. Native QEMU forks still require `backend='qemu-dos'`.
There is no conversion of machine states between engines. The saved-script
grammar, v1 text-host configuration, IDA endpoint selection, explicit
`dosbox-qemu`, Rust-DOS, raw machines and Windows keep their existing contracts.

## What the evidence means

The [reviewed parent](DOSBOX_QEMU_CAPABILITY_INVENTORY.md#current-remaining-work)
at `291f11df` selected DOSBox-X. The [candidate review](DOS_QEMU_DEFAULT_REQUALIFICATION.md)
at `772d18d0` covers the QEMU dispatch implementation at `25fd7811`.
On a matching installation with all three packages, `fdisbull dos-migration`
reports `status=qualified`, `default_backend=qemu-dos`,
`reviewed_default_backend=qemu-dos` and `default_switch_gate.eligible=true`.
The switch gate is eligible for review only. It grants no release, installation,
automatic fallback or removal authority.

The gate checks the independent decisions for 145 operations in 18 groups
and seven campaigns. It compares the installed package files and propagates
reopened decisions through the supplying groups. The source audit also
checks the plan, fixtures, helper tests and patches. A metadata query runs
no guest. For example, inspect `campaign_reviews.cold-restore-and-epoch.timing`
for the recorded cold-minus-original offsets. The ordinary clock cut may
drift in either direction. The tick-aligned and both synchronous PIO cases
require zero drift at the measured arrivals.

Use `--candidate` with the [offline install check](QEMU_DOS_OFFLINE.md)
and [source archive check](DOS_QEMU_MIGRATION.md#check-a-tool-only-package-against-the-legacy-references).
Both refuse a stale or incomplete review. The ordinary release path
continues to reject a local candidate. Native test
`tests/test_dos_default_candidate_native.py` requires
`FDISBULL_REQUIRE_QEMU_DEFAULT=1`, the inputs above and `FDISBULL_QEMU_IMG`
for its checkpoint cases. Run it in isolation, with one guest owner at a time.
For installed console scripts also set `FDISBULL_REQUIRE_DOS_TOOLS_CLI=1`.
