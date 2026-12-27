"""Real FDB mapping and x86 decode with an authored DOSBox-X transport."""
import base64
import hashlib

import pytest

from fdisbull.debugger import DebugSession
from fdisbull.project import Project


@pytest.fixture
def session(tmp_path):
    source = tmp_path / 'EDGE.COM'
    source.write_bytes(b'\x90' * 32)
    with Project.create(tmp_path / 'edge.fdb', source, image='com') as project:
        s = DebugSession.__new__(DebugSession)
        s.project, s.run_id, s.version = project, 'host', project.version()
        s.dos = project._document(s.version['id'])['dos']
        s.static_base = s.dos['image_base']
        s.runtime_load = s.dos['load_segment'] + 0x1000
        s.runtime_base = s.runtime_load * 16 + 0x100
        s.delta = s.runtime_base - s.static_base
        s.module_size = len(source.read_bytes())
        s.live = bytearray(source.read_bytes())
        s.reads, s.created, s.events = [], [], []
        s.cpu_mode = 'real'
        s.widths = {}
        s._event = lambda op, evidence: s.events.append((op, evidence))

        def rpc(method, params=None):
            if method == 'state.get_registers':
                return dict(cpu_mode=s.cpu_mode, segments=dict(cs=hex(s.runtime_load)),
                            instruction_pointer='0x100', **s.widths)
            if method == 'memory.read':
                assert params['view'] == 'execute' and params['address']['space'] == 'linear'
                start = int(params['address']['offset'], 16) - s.runtime_base
                length = params['length']
                s.reads.append((start, length))
                assert 0 <= start < start + length <= len(s.live)
                data = s.live[start:start + length]
                return dict(data_base64=base64.b64encode(data).decode('ascii'),
                            sha256=hashlib.sha256(data).hexdigest(), layer_generation=3)
            assert method == 'breakpoints.create'
            s.created.append(params)
            return dict(breakpoint_id='bp-1')

        s.call = rpc
        yield s


@pytest.mark.parametrize('offset, expected', [(0, 15), (30, 2), (31, 1)])
def test_execute_decodes_one_complete_live_instruction(session, offset, expected):
    s = session
    # The authored file contains only NOPs. Execute bytes are authoritative.
    data = b'\xcc' if expected == 1 else b'\xcd\x21'
    s.live[offset:offset + len(data)] = data
    result = s.breakpoint(s.static_base + offset, view='execute')
    assert s.reads == [(offset, expected)]
    assert result['runtime_bytes'] == data.hex() and result['generation'] == 3
    assert result['bytes_verified'] and not result['static_bytes_verified']
    assert len(s.created) == len(s.events) == 1
    target = s.created[0]['address']
    assert (int(target['segment'], 16), int(target['offset'], 16)) == (s.runtime_load, 0x100 + offset)


@pytest.mark.parametrize('edge', ['allocation', 'segment', 'conventional'])
@pytest.mark.parametrize('opcode', [0x90, 0xcd])
def test_execute_never_decodes_past_boundary(session, edge, opcode):
    s = session
    offset = 31 if edge == 'allocation' else 15
    address = s.static_base + offset
    cs = None
    if edge == 'segment':
        cs = (address - 0xffff) // 16
    if edge == 'conventional':
        s.runtime_base = 0xa0000 - 16
        s.runtime_load = (s.runtime_base - 0x100) // 16
        s.delta = s.runtime_base - s.static_base
    s.live[offset] = opcode
    if opcode == 0xcd:
        with pytest.raises(ValueError, match='no valid instruction'):
            s.breakpoint(address, cs=cs, view='execute')
        assert not s.created and not s.events
    else:
        assert s.breakpoint(address, cs=cs, view='execute')['runtime_bytes'] == '90'
        assert len(s.created) == 1
    assert s.reads == [(offset, 1)]


@pytest.mark.parametrize('invalid', ['outside', 'protected', 'bad-cs'])
def test_execute_boundary_preserves_mapping_admission(session, invalid):
    s = session
    if invalid == 'protected':
        s.cpu_mode = 'protected'
    address = s.static_base + (32 if invalid == 'outside' else 0)
    with pytest.raises(ValueError):
        s.breakpoint(address, cs=0 if invalid == 'bad-cs' else None, view='execute')
    assert not s.reads and not s.created and not s.events


@pytest.mark.parametrize('widths', [
    dict(code_bits=32),
    dict(address_context=dict(code_bits=32)),
    dict(code_bits=16, address_context=dict(code_bits=32)),
    dict(code_bits=32, address_context=dict(code_bits=16)),
    dict(code_bits=32, address_context=dict(code_bits=32)),
    dict(code_bits=None),
    dict(address_context=dict(code_bits=16.0)),
    dict(address_context='unknown'),
])
def test_execute_refuses_non_16_or_conflicting_width_before_read(session, widths):
    from iced_x86 import Decoder
    # MOV AX,1234h is a truncated MOV EAX,imm32 in a big code segment.
    data = bytes.fromhex('b83412')
    assert not Decoder(16, data).decode().is_invalid and Decoder(32, data).decode().is_invalid
    session.live[-3:] = data
    session.widths = widths
    with pytest.raises(ValueError, match='16-bit'):
        session.breakpoint(session.static_base + 29, view='execute')
    assert not session.reads and not session.created and not session.events


@pytest.mark.parametrize('widths', [
    {}, dict(code_bits=16), dict(address_context=dict(code_bits=16)),
    dict(code_bits=16, address_context=dict(code_bits=16, stack_bits=32)),
])
@pytest.mark.parametrize('code', ['b83412', '67a178563412', '66b878563412'])
def test_execute_accepts_legacy_and_16_bit_defaults_with_instruction_overrides(session, widths, code):
    # 67h and 66h override the address or operand width of this instruction.
    # Neither changes the default code width of the enclosing segment.
    data = bytes.fromhex(code)
    offset = len(session.live) - len(data)
    session.live[offset:] = data
    session.widths = widths
    result = session.breakpoint(session.static_base + offset, view='execute')
    assert result['runtime_bytes'] == code and len(session.created) == 1
    assert session.reads == [(offset, len(data))]
