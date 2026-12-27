"""Pure frame checks for the source-linked INT 28h probe. No machine is started."""
import struct
from types import SimpleNamespace
import pytest
import test_qemu_five_dice_idle_native as native


def _fixture(fault):
    # Synthetic segments are deliberately unrelated to a real guest run.
    psp, user_ss, original_sp = 0x416, 0x527, 0xfef0
    handler_cs, handler_ip = 0x80, 0x111
    idle_cs, idle_ip = 0x200, 0x500
    stack_ss, stack_sp = 0x18, 0x210
    user_sp = original_sp - 24
    nested = [idle_ip, idle_cs, 0x202, user_sp, user_ss, user_ss, user_sp, 0, 0, 0]
    application = [0x140, 0, 0, 0, 0, 0, 0, 0, 0, 0x1c6, psp, 0x202]
    if fault == 'bad-idle-frame':
        nested[5] += 1
    if fault == 'wrong-user-sp':
        nested[3] -= 2
    if fault == 'different-read':
        application[0] = 0x800
    if fault == 'different-program':
        application[10] += 1
    if fault == 'different-return':
        application[9] += 1
    if fault == 'alternate-psp-frame':
        nested[3] = nested[6] = user_sp - 2
    data = {
        0x28 * 4: struct.pack('<HH', handler_ip, handler_cs),
        handler_cs * 16 + handler_ip: b'\x90' if fault == 'not-iret' else b'\xcf',
        stack_ss * 16 + stack_sp: struct.pack('<10H', *nested),
        idle_cs * 16 + idle_ip - 2: b'\xcd\x2a' if fault == 'aliased-vector' else b'\xcd\x28',
        psp * 16 + 0x2e: struct.pack('<HH', user_sp-2 if fault == 'alternate-psp-frame' else user_sp, user_ss),
        user_ss * 16 + user_sp: struct.pack('<12H', *application),
        psp * 16 + 0x1c2: bytes.fromhex('b408cd21' if fault == 'wrong-source' else 'b401cd21'),
    }
    regs = dict(cpu_mode='real', linear_pc=hex(handler_cs*16+handler_ip),
                instruction_pointer=hex(handler_ip), registers=dict(cs=hex(handler_cs), ss=hex(stack_ss), rsp=hex(stack_sp)))
    if fault == 'wrong-pc':
        regs['linear_pc'] = '0x1234'
    if fault == 'wrong-mode':
        regs['cpu_mode'] = 'protected'
    if fault == 'wrong-cs':
        regs['registers']['cs'] = '0x0'

    def memory(address, length, space):
        assert space == 'physical'
        content = data[address]
        assert len(content) == length
        return {'hex':content.hex()}

    debug = SimpleNamespace(registers=lambda: regs, memory=memory)
    caller = psp, user_ss, original_sp
    vector = handler_cs, handler_ip
    return debug, caller, vector


def test_matches_both_frames_with_distinct_user_and_kernel_stacks():
    observation = native._idle_observation(*_fixture(None))
    assert observation['vector'] == '0080:0111'
    assert observation['idle_return'] == '0200:0500'
    assert observation['read_return'] == '0416:01c6'
    assert len(observation['interrupt_frames_sha256']) == 64


@pytest.mark.parametrize('fault', [
    'bad-idle-frame', 'wrong-user-sp', 'different-read', 'different-program', 'different-return',
    'alternate-psp-frame', 'not-iret', 'aliased-vector', 'wrong-source', 'wrong-pc', 'wrong-mode', 'wrong-cs',
])
def test_rejects_inconsistent_idle_boundary(fault):
    with pytest.raises(AssertionError):
        native._idle_observation(*_fixture(fault))
