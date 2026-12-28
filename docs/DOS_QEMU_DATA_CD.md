# A read-only data CD with native QEMU DOS

Use this profile when a small DOS program expects its executable and
selected files on C: and reads data from D:. It prepares one private IDE
disk for an original COM or classic DOS MZ. The usual QEMU workspace uses
D: for program files, so these profiles cannot share a drive layout.

The program runs under FreeDOS with the SHSUCDHD image driver and SHSUCDX
redirector. This is a DOS data drive. Applications that require a physical
ATAPI device, audio tracks, disc changes, mixed-mode media or a particular
MSCDEX implementation need separate support. Keep the
[DOSBox-X launch profile](DOS_FORMATS_AND_RTLINK.md#dosbox-x-launch-options)
available for those cases.

## Inputs

Use a local [FreeDOS runtime](DOS_FILE_LAYERS.md#runtime-selection) with the original
`source/kernel.zip` and `source/freecom.zip` files. Select NASM and
mcopy explicitly. The builder assembles the FAT16 boot sector from the
runtime's matching kernel source and checks the result. Supply the two
unchanged driver archives locally. No guest software or CD is distributed
with the Python tool.

| Input | SHA-256 of the required ZIP |
|---|---|
| [SHSUCD image suite 3-3](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/dos/shsucdx/other/) (`shcd3-3.zip`) | `d5212378770c4a2ed3b7f59b0fc53260c9c8f3d749aebac0a1a395df83c07463` |
| [FreeDOS 1.4 SHSUCDX 3.09](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.4/html/en/base/shsucdx/20250410.1/index.html) (`shsucdx.zip`) | `f6849b0e90753ead8a85f989749a433c27c0478ed4b31166c3d6d79e3e58059b` |

The [image driver](https://github.com/adoxa/shsucd/blob/master/image.txt)
opens a private copy of the ISO. The [redirector](https://github.com/adoxa/shsucd/blob/master/shsucdx.txt)
must select D: as its first drive. If the driver fails or the redirector
does not return drive number 4, the startup batch prints
`FDBCD drive D unavailable` and waits before the loader. A normal managed
launch then expires at its boot deadline.

* A cooked `.iso` must have whole 2,048-byte sectors, a primary descriptor
  at sector 16 and a complete bounded ISO 9660 primary tree. The physical
  length must equal the declared volume length.
* A `.cue` or `.ins` can name one Mode 1 data track with INDEX 01 at zero
  and no gaps. Both 2,048-byte and 2,352-byte sectors are supported.
  Every raw sector must have Mode 1 framing. EDC and ECC are outside this check.
* The ISO payload and up to 128 selected C: companion files together may
  occupy **44 MiB**. Select nonempty files with distinct DOS 8.3 names.
  The builder never copies a directory implicitly. Its 49 MiB disk contains
  a 48 MiB FAT16 volume and a 1 MiB partition offset. Check
  `program_capacity_bytes` for the remaining executable budget.
* C: includes a private, read-only copy of the disc file. Treat the disk
  and all saved machine states as private copies of the original content.
  The guest does not have a host directory mount. Closing the session
  discards ordinary runtime writes unless captured in a compatible checkpoint.

## Prepare and start

Choose a new image in an existing private directory outside Git. Pass
absolute paths. For an application without a side file omit `--companion`.
Use a new path for the JSON receipt too.
The selected executable is staged by the normal native DOS launcher at
session start, so do not also list it as a companion.

```sh
python3 -I -m fdisbull.dos_cd_runtime "$DISC" "$PRIVATE/boot.img" \
  --freedos-runtime "$FDISBULL_FREEDOS_RUNTIME" --nasm "$NASM" \
  --shsucdhd "$FDISBULL_SHSUCDHD_PACKAGE" --shsucdx "$FDISBULL_SHSUCDX_PACKAGE" \
  --companion "$GAME/SIDE.DAT" > "$PRIVATE/boot.json"
```

The JSON result reports the input hashes, cooked disc, guest profile and
member hashes. `mount_observed` remains false until a guest checks the drive.
A pre-existing output is never replaced. If private cleanup fails after
publication, the command reports the failure separately and still prints
the published identity. Check the existing result before doing anything else.

Use the receipt-aware command for a checked launch. It verifies the boot
code and disk layout, startup files, installed drivers, program budget and
embedded disc against the preparation receipt. The normal debugger checks
the image hash again before launch. The receipt identifies the original
sources for future comparison. Only the cooked copy is needed to reopen.
After the launch reply, use the usual JSON debugger methods and run ID.
EOF closes the session.

```sh
python3 -I -m fdisbull.dos_session "$PROJECT" --backend qemu-dos \
  --executable "$FDISBULL_QEMU_DOS" --game-dir "$GAME" \
  --prepared-cd "$PRIVATE/boot.json" --dos-mcopy "$FDISBULL_QEMU_DOS_MCOPY" \
  --qemu-firmware "$FDISBULL_QEMU_DOS_FIRMWARE" --qemu-transport pipe \
  --qemu-clock virtual --qemu-checkpoint-tool "$FDISBULL_QEMU_IMG" \
  --dos-arguments ' -p TEST'
```

The existing `fdisbull-dos debug` also accepts the image directly through
`--backend qemu-dos --dos-boot-image "$PRIVATE/boot.img"`. That route
uses generic disk admission. It cannot verify the separate CD receipt.

For a Python launch use the same preparation and admission. Pick a fresh
output name if you already built the disk at the command line.

```python
from fdisbull.dos_cd_runtime import build_cd_image
from fdisbull.dos_session import open_session
from fdisbull.project import Project

receipt = build_cd_image(
    disc, private / "python-boot.img", freedos_runtime=runtime, nasm=nasm,
    shsucdhd=image_package, shsucdx=redirector_package,
    companions=[game / "SIDE.DAT"],
)
with Project(database) as project:
    with open_session(
        project, qemu, game, backend="qemu-dos", prepared_cd=receipt,
        dos_arguments=" -p TEST", dos_mcopy=mcopy, qemu_firmware=firmware,
        qemu_checkpoint_tool=qemu_img, qemu_clock="virtual", qemu_transport="pipe",
    ) as debug:
        print(debug.dos_process_info())
```

The helper also accepts an ordinary native workspace using
`backend="qemu-dos", freedos_runtime=runtime` without `prepared_cd`.
The [local candidate](DOS_QEMU_DEFAULT_CANDIDATE.md) selects native QEMU
for new COM/MZ launches with an omitted backend. The native path uses a
CP437 `dos_arguments` string. Set `backend="dosbox"` for its `arguments`
list and `cd_image` path.
Incompatible options and failed launches never select another backend.

## Acceptance and limits

The independent authored tests use the same COM and MZ programs on the
selected engines. They check distinct C: and D: file contents, the PSP
command tail, the actual write and file-create results, the original data
after those attempts and exit 37. A successful read/write open alone does
not establish writable media. On the tested FreeDOS profile the write
and create operations both returned DOS error 1. Both DOSBox-X references
returned 8 and 5 respectively. Programs that branch on the specific DOS
error may behave differently.

Native checks also preserve an open file cursor across replacement and
project reopen. A different volume label with otherwise identical files
invalidates a checkpoint before the current session is replaced. Missing
media or a missing redirector must stop before the test loader runs.
The last-sector case includes a 2 KiB C: file and reaches the exact
44 MiB combined limit. These checks are independent of the earlier 145-operation inventory.
They do not qualify general CD software, boot timing or distribution approval.

Run the host selection with `python -m pytest -q tests/test_dos_cd_runtime.py`.
Select the runtime variables above plus a private external target store
and a private pytest temporary directory outside Git. Use a different
directory for each run. Test the stable and layers references separately.

```sh
FDISBULL_REQUIRE_QEMU_CD=1 python -m pytest -q -x \
  --basetemp="$PRIVATE/qemu" tests/test_qemu_dos_cd_native.py

FDISBULL_REQUIRE_CD_REFERENCE=1 FDISBULL_DOSBOX="$REFERENCE" \
  python -m pytest -q -x --require-native \
  --basetemp="$PRIVATE/reference" tests/test_dos_cd_reference_native.py
```
