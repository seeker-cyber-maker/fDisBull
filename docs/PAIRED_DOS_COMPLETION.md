# Selected DOS completion at the EXEC boundary

The [paired boundary test](../tests/test_paired_dos_completion_boundary_native.py)
runs the same resident COM as the selected program and as an EXEC child of
a selected COM parent. It uses both DOS AH=31h and legacy INT 27h on
DOSBox-X and QEMU DOS. The test requires the existing paired DOS inputs and
NASM for the parent fixture.

| Selection | Observed boundary | Required terminal result |
| --- | --- | --- |
| Resident COM | Stop on the terminating interrupt | `guest_tsr` for that PSP |
| Parent COM | Stop on EXEC, on its return instruction, and after the parent calls the installed handler | `guest_exit` for the parent PSP, code 17 |

On the nested route the new INT 60h pointer already identifies a different
PSP at the first parent instruction after EXEC. The parent's marker and
status are still untouched. The next stop checks the handler response,
marker and DOS child termination category. INT 27h has no portable requested
exit code, so the comparison constrains its resident category only.

The final saved script intentionally expects the opposite terminal result.
It must fail on its first step, retain the actual stop and skip its register
read. The test reopens the project and verifies the stored script and report.
DOSBox-X reports an exited debugger session. QEMU reports a stopped machine
at the DOS helper, with the selected process exited or resident. The common
assertions do not require equal register snapshots or equal PSP addresses
across backends.
