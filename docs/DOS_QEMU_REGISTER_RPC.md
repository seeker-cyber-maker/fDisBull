# Local DOS register reads and guarded general register writes

`debug.call('state.get_registers')` reads a stopped, active DOS process.
The only optional parameter is `session_id`. The caller must first resolve
any outstanding asynchronous run. The projection uses one `debug.registers()`
observation and retains its complete QEMU reply under `native_result`.
QEMU's cooperative session revision identifies the observation. It cannot
detect unrelated external control of the VM.

The shared DOSBox-X fields are eight 32-bit `general` values, six 16-bit
`segments`, `instruction_pointer`, `flags` and `cpu_mode`. The hex strings
use uppercase digits with a lowercase `0x` prefix. A wide XML register bank
is usable only where each projected value fits exactly. The reader requires
one stopped CPU, a matching instruction pointer and consistent selectors
and flags. The ordinary profile requires unpaged real mode and 16-bit code
and stack. It refuses unsupported or incomplete observations.
QEMU's observed CS base determines the linear PC.
The projection makes no static source address claim.

An admitted [QEMM DOS process](DOS_QEMU_VENDOR_GUESTS.md) also permits
read-only projection of a V86 stop or a flat 32-bit protected stop under the
same paging controls. A protected stop may occur as the manager waits for
keyboard input. Its reported PC and selectors belong to the stopped CPU.
They do not identify the DOS application's current instruction. The
`execution.step` projection uses that exact stop's native register record.

The reply includes `code_bits`, `stack_bits` and an `address_context` with
both widths, CPU mode, paging, A20 and CR0, CR3 and CR4. QEMU supplies
these values through the monitor. Each control register also present in
the GDB bank must agree. Unknown A20 state or missing monitor controls
fail the request. The paired test passes each context through
`runtime_observations._memory_context` for linear memory. Different DOS
boot environments can legitimately leave A20 in different states.

Run `tests/test_qemu_register_rpc.py` for host checks. The serial paired
test in `tests/test_qemu_register_rpc_native.py` requires
`FDISBULL_REQUIRE_QEMU_CONTROL_RPC=1`, `FDISBULL_REQUIRE_QEMU_DOS_OS=1`
and caller-supplied `FDISBULL_DOSBOX`, `FDISBULL_QEMU_DOS`,
`FDISBULL_QEMU_DOS_BOOT_IMAGE`, `FDISBULL_QEMU_DOS_MCOPY` and optional
`FDISBULL_QEMU_DOS_FIRMWARE`. Use the host's VM admission procedure.
The guest sets all eight general registers, loads FS and GS from CS,
compares AX with itself, sets carry and clears direction. At IP `013Ah`
each backend must report the authored values and the same arithmetic
and direction flags. Absolute segment placement and other flag bits may
vary. The program then exits with code 42.

`debug.call('state.set_register', {'register': 'EAX', 'value': 37})`
edits one full 32-bit general register on a stopped, active, unpaged real-mode
child. The accepted names are EAX, EBX, ECX, EDX, ESI, EDI, EBP and ESP, in
uppercase. The value is an integer from 0 through `0xFFFFFFFF`. A matching
`session_id` is optional. The adapter reads a coherent register bank, uses
the observed native value as the expected-value guard for the one native
write, then verifies its native receipt and a fresh stopped readback. It
returns DOSBox-X's `completed`, `session_id` and `state_revision` fields,
along with the original and new value, native receipt, process epoch and
revision scope. A dispatched write with an uncertain result closes and
quarantines the original QEMU machine without retry.

This setter does not cover partial-width aliases, EIP, segment registers,
FLAGS, protected or paged CPU state, or broad DOSBox-X state-fork semantics.
The host checks are `tests/test_qemu_register_write_rpc.py`. The paired
authored COM check in `tests/test_qemu_register_write_rpc_native.py` sets
EAX before guest execution and requires the same exit code on both backends.
