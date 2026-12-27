# QEMU DOS memory.read and memory.write

A stopped, active DOS selection supports the following local debugger call.

```python
reply = debug.call("memory.read", {
    "address": {"space": "segmented", "segment": "0x180A", "offset": "0x0000010B"},
    "length": 3,
})
```

Use a current guest address. This example reads the same conventional RAM as
a linear request at `0x000181AB`. Address fields use literal `0x` and exactly
four hex digits for a segment or eight for an offset. The reply uses uppercase
digits. A segmented request computes a real-mode paragraph plus a 16-bit
offset and refuses a span that wraps. Linear and physical requests omit
`segment`. Linear and paragraph reads use QEMU's virtual transport. The
ordinary profile requires a verified unpaged real CPU. Physical requests use its physical
transport. All three require the whole range below `0xA0000`, a single
stopped vCPU and 1 through 65,536 bytes. These reads do not infer process
ownership, a static source location, loaded segment caches or selectors.

For a [selected QEMM V86 launch](DOS_QEMU_VENDOR_GUESTS.md) the read-only
route accepts V86 paragraphs and explicit linear or physical addresses. At a
flat 32-bit protected stop it accepts only linear or physical addresses.
The address range and length limits above still apply. A virtual read
requires the launch paging controls and two walks over present 4 KiB pages.
Each table access and backing extent must fall in ordinary PC RAM. The same
table entries and physical bytes must be observed before and after the
native virtual read. The result includes `page_readback` with the observed
entries, physical ranges and pass count. A physical request bypasses paging
and makes no claim of correspondence to a virtual address. Neither route
retains a binding or allows paged binding edits.

The only optional fields are a matching `session_id` and `view="ram"`.
The paired DOSBox-X executable also accepted other view strings without
establishing distinct fetch semantics. QEMU refuses those strings, active
layers and task-private views.

The unpaged real-mode DOS selection also accepts a guarded RAM write.
First read exactly the intended range, then pass its SHA-256 and replacement
bytes in canonical Base64 form.

```python
before = debug.call("memory.read", {"address": address, "length": len(new_bytes)})
reply = debug.call("memory.write", {
    "address": address,
    "expected_sha256": before["sha256"],
    "data_base64": base64.b64encode(new_bytes).decode("ascii"),
})
```

The write accepts 1 through 65,536 bytes wholly in conventional RAM, the
same three address spaces and an optional `view="ram"` or matching
`session_id`. It compares the hash against a fresh stopped read before native
I/O. The native write also compares the original bytes. The reply contains
`before_sha256`, `after_sha256`, `byte_count`, `address`, `session_id`,
`state_revision`, `capture_epoch`, `native_result` and the observed address
context. The adapter reads the bytes again and verifies the stopped process
lifetime before returning. If a dispatched native write or its verification
has an uncertain result, it closes and quarantines that QEMU machine without
retrying the mutation. These guards do not make the write atomic with an
external guest or host actor. Protected mode, paging, views, active layers
and broader DOSBox-X write behavior remain outside this subset.

The shared fields are `address`, `byte_count`, `data_base64`, `sha256`,
`session_id` and `state_revision`. QEMU retains the native machine receipt
in `native_result` and includes the address context, process capture epoch
and cooperative revision scope. The revision tracks session controls. It
cannot establish an atomic machine snapshot. Changes in observed stop,
owner, process lifetime or revision during the read invalidate the result.

Host checks live in `tests/test_qemu_memory_rpc.py`. With the paired DOS
inputs, enable `FDISBULL_REQUIRE_QEMU_CONTROL_RPC=1` and
`FDISBULL_REQUIRE_QEMU_DOS_OS=1` for `tests/test_qemu_memory_rpc_native.py`.
The paired test checks an authored COM word before and after guest execution
through all three address forms.
Host write checks live in `tests/test_qemu_memory_write_rpc.py`; the paired
authored COM check is `tests/test_qemu_memory_write_rpc_native.py`. It writes
a DOS exit word at one stopped point and verifies the same exit code on
DOSBox-X and QEMU.
