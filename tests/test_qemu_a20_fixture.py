"""Check the emitted boot-sector boundaries and the absence of gate rewrites on resume."""
import os
import shutil

from iced_x86 import Decoder, Mnemonic, OpKind, Register
import pytest

from support.dos_memory_services import a20_boot_sector, check_a20_bios_status


@pytest.fixture
def nasm():
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    if not nasm:
        pytest.skip('NASM required for the A20 guest')
    return nasm


@pytest.fixture
def boot(tmp_path, nasm):
    sector, report, stops = a20_boot_sector(tmp_path, nasm)
    instructions = list(Decoder(16, sector[:report - 0x7c00], ip=0x7c00))
    return sector, report, stops, instructions


def test_boot_guest_port_writes_keep_reset_clear(boot):
    sector, report, stops, instructions = boot
    assert sector[510:] == b'\x55\xaa' and len(sector) == 512
    assert 0x7c00 < min(stops) < max(stops) < report < 0x7e00 - 6
    assert [i.ip for i in instructions if i.mnemonic == Mnemonic.NOP] == stops
    assert instructions[0].mnemonic == Mnemonic.CLI
    assert not any(i.mnemonic in (Mnemonic.INT, Mnemonic.STI) for i in instructions)
    writes = [i for i in instructions if i.mnemonic == Mnemonic.OUT]
    assert len(writes) == 4
    for write, enabled in zip(writes, (True, False, True, False), strict=True):
        # IN AL,92h / AND AL,FCh / optional OR AL,2 / OUT 92h,AL
        gate = bytes.fromhex('e492 24fc 0c02 e692' if enabled else 'e492 24fc e692')
        end = write.next_ip - 0x7c00
        assert sector[end - len(gate):end] == gate


@pytest.mark.parametrize('checkpoint', [1, 4])
def test_first_resumed_sample_reads_both_addresses_without_reprogramming(boot, checkpoint):
    _, report, stops, instructions = boot
    sample = [i for i in instructions if stops[checkpoint] < i.ip < stops[checkpoint + 1]]
    assert [i.mnemonic for i in sample] == [Mnemonic.MOV, Mnemonic.IN] + [Mnemonic.MOV] * 5
    assert sample[1].immediate8 == 0x92
    assert [(i.memory_segment, i.memory_displacement) for i in sample if i.op1_kind == OpKind.MEMORY] == [
        (Register.DS, 0x8000), (Register.ES, 0x8010)]
    assert [(i.memory_segment, i.memory_displacement) for i in sample if i.op0_kind == OpKind.MEMORY] == [
        (Register.DS, report + offset) for offset in (0, 1, 2, 4)]


def test_bios_guest_queries_each_stop_without_direct_port_io(tmp_path, nasm):
    sector, report, stops = a20_boot_sector(tmp_path, nasm, bios=True)
    assert report + 14 <= 0x7c00 + 486
    instructions = list(Decoder(16, sector[:report - 0x7c00], ip=0x7c00))
    assert not any(i.mnemonic in (Mnemonic.IN, Mnemonic.OUT) for i in instructions)
    assert [i.ip for i in instructions if i.mnemonic == Mnemonic.NOP] == stops
    calls = []
    for pos, instruction in enumerate(instructions):
        if instruction.mnemonic == Mnemonic.INT:
            assert instruction.immediate8 == 0x15
            move, carry = instructions[pos - 2:pos]
            assert carry.mnemonic == Mnemonic.STC
            assert move.mnemonic == Mnemonic.MOV and move.op0_register == Register.AX
            assert move.op1_kind == OpKind.IMMEDIATE16
            calls.append((instruction.ip, move.immediate16))
    assert [ax for _, ax in calls] == [
        0x2403, 0x2401, 0x2402, 0x2400, 0x2402, 0x2402, 0x2402,
        0x2401, 0x2402, 0x2402, 0x2402, 0x2400, 0x2402]
    for index in (1, 4):
        assert [ax for pc, ax in calls if stops[index] < pc < stops[index + 1]] == [0x2402]


@pytest.mark.parametrize('position,operation', [
    (0, 'query'), (1, 'query'), (2, 'switch'), (3, 'switch'), (4, 'support'), (5, 'support'),
])
def test_bios_error_fields_refuse_even_when_al_matches(position, operation):
    reply = bytearray.fromhex('0000 0000 0000 0300')
    reply[position] = 1 if position % 2 else 0x86
    with pytest.raises(ValueError, match=operation + ' failed'):
        check_a20_bios_status(reply, 1, True)


def test_bios_method_mask_and_query_are_independent():
    reply = bytes.fromhex('0000 0000 0000 0300')
    assert check_a20_bios_status(reply, 0, False) == 3
    assert check_a20_bios_status(reply, 1, True) == 3
    with pytest.raises(ValueError, match='no standard gate'):
        check_a20_bios_status(bytes(8), 1, True)
    with pytest.raises(ValueError, match='query mismatch'):
        check_a20_bios_status(reply, 1, False)


@pytest.mark.parametrize('nested', [False, True])
def test_xms_client_uses_local_locks_and_requeries_before_reopening(tmp_path, nasm, nested):
    from support.dos_memory_services import xms_a20_client

    program = xms_a20_client(tmp_path, nasm, nested=nested)
    # Only the final pointer to the XMS entry point is data.
    instructions = list(Decoder(16, program[:-4], ip=0x100))
    assert not any(i.mnemonic in (Mnemonic.OUT, Mnemonic.IN) for i in instructions)
    assert [i.immediate8 for i in instructions if i.mnemonic == Mnemonic.INT] == [0x2f, 0x2f, 0x21, 0x21]
    requests = []
    for n, instruction in enumerate(instructions):
        if instruction.is_call_far_indirect:
            assert instruction.memory_displacement == 0x100 + len(program) - 4
            selector = instructions[n - 1]
            assert selector.mnemonic == Mnemonic.MOV and selector.op0_register == Register.AH
            requests.append(selector.immediate8)
        elif instruction.is_call_far:
            requests.append(instruction.far_branch_selector * 16 + instruction.far_branch16)
    assert requests == [
        1, 7, 5, 7, 0x71234,  # request HMA, query, local enable and sample
        6, 7, 0x71244,        # release, query and save
        7, 0x71234,           # query and sample before any new request
        5, 7, 0x71244,
        5,                    # second local lock
        *([7, 0x71254] if nested else []),
        6, 7, 0x71234,        # release the nested lock only
        6, 7, 0x71244,
        2, 7, 0x71234,        # release HMA
    ]
