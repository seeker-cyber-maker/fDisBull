"""Assembler checks for the independent guest clients. No driver or VM required."""
import os
import shutil
import struct

from iced_x86 import Decoder
import pytest

from support.dos_memory_services import ems_client, hma_client, xms_client


@pytest.fixture
def nasm():
    assembler = os.environ.get('NASM') or shutil.which('nasm')
    if not assembler:
        pytest.skip('NASM required for DOS memory service client assembly')
    return assembler


def test_xms_layout_has_two_independent_move_descriptors_and_a_poisoned_destination(tmp_path, nasm):
    code, labels = xms_client(tmp_path, nasm)
    image = bytes(0x100) + code
    start, end = labels['source'], labels['destination']
    assert end == start + 1024
    assert image[start:end] == bytes((73 * i + i // 8 + 19) % 256 for i in range(1024))
    assert image[end:end + 1024] == b'\xcc' * 1024
    assert struct.unpack_from('<IHIHI', image, start - 32) == (1024, 0, start, 0, 896)
    assert struct.unpack_from('<IHIHI', image, start - 16) == (1024, 0, 896, 0, end)
    assert image[labels['locked']] == image[labels['released']] == 0x90
    assert labels['locked'] < labels['released'] < labels['stage'] < start - 32


def test_hma_report_and_code_do_not_overlap(tmp_path, nasm):
    code, labels = hma_client(tmp_path, nasm)
    image = bytes(0x100) + code
    assert labels['written'] < labels['released'] < labels['report']
    assert image[labels['written']] == image[labels['released']] == 0x90
    assert image[labels['report']:-10] == bytes(12) + b'\xff' * 5


def test_ems_success_path_visits_same_window_again_after_guest_remap(tmp_path, nasm):
    code = ems_client(tmp_path, nasm)
    calls = []
    for instruction in Decoder(16, code, ip=0x100):
        if instruction.is_call_far:
            calls.append(instruction.far_branch_selector * 16 + instruction.far_branch16)
    assert calls == [0x71234, 0x71244, 0x71234, 0x71254, 0x71254]
    assert len(code) < 0x1000


def test_qemm_ledger_starts_with_a_single_record_and_empty_result_buffers(tmp_path, nasm):
    from support.qemm_ledger import PAYLOAD, ledger
    code, labels = ledger(tmp_path, nasm)
    image = bytes(256) + code
    assert PAYLOAD == b'guest-book-1234!' and code.count(PAYLOAD) == 1
    order = ('wait_shift', 'ready', 'read_end', 'painted', 'closing', 'closed', 'confirmed', 'payload', 'report')
    assert sorted(labels.values()) == [labels[k] for k in order]
    assert image[labels['closing']:labels['closing'] + 4] == b'\xb4\x3e\xcd\x21'
    assert image[labels['closed']] == 0x90
    assert b'\xb8\x00\x3d' not in image[labels['ready']:labels['closed']]
    assert b'\xb8\x00\x3d' in image[labels['closed']:labels['confirmed']]
    assert image[labels['ready']] == image[labels['painted']] == 0x90
    assert image[labels['payload']:labels['report']] == PAYLOAD
    assert image[labels['report']:] == bytes(18) + b'\xff\xff' + bytes(36)
    # Each XMS move transfers only the prefix. The other eight bytes have
    # to come from two mappings of the same EMS page frame.
    put = struct.pack('<I4HI', 8, 0, labels['payload'], 0, 0, 256)
    get = struct.pack('<IHI3H', 8, 0, 256, 0, labels['report'] + 40, 0)
    assert code.count(put + get) == 1
    assert b'FBOOK.BIN\0' in code
    assert image[labels['ready']:labels['painted']].count(b'\xb4\x3f') == 2
    assert b'\xb8\x00\x42' not in image[labels['ready']:labels['painted']]
