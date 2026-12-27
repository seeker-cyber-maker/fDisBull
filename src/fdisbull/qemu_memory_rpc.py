"""Stopped QEMU DOS conventional RAM reads and guarded writes."""
from contextlib import nullcontext
import base64
import binascii
import hashlib
import re
import time

from .debug_errors import DebuggerError
from .qemu_dos_v86 import page_witness, selected_context
from .qemu_execution_rpc import _bound
from .qemu_execution_rpc import _owner
from .qemu_session_revision import session_revision


def _field(value, digits):
    if type(value) is not str or not re.fullmatch(rf'0x[0-9a-fA-F]{{{digits}}}', value):
        raise ValueError(f'memory.read requires 0x followed by {digits} hexadecimal digits')
    return int(value, 16)


def _request(params):
    if (type(params) is not dict or set(params) - {'address', 'length', 'view'}
            or params.get('view', 'ram') != 'ram'):
        raise ValueError('memory.read accepts only address, length and an optional RAM view')
    length = params.get('length')
    if type(length) is not int or not 1 <= length <= 65536:
        raise ValueError('memory.read length must be an integer from 1 to 65536')
    address = params.get('address')
    if type(address) is not dict or address.get('space') not in ('linear', 'segmented', 'physical'):
        raise ValueError('memory.read requires a linear, segmented or physical address')
    space = address['space']
    keys = {'space', 'offset', 'segment'} if space == 'segmented' else {'space', 'offset'}
    if set(address) != keys:
        raise ValueError('Unexpected or missing memory.read address fields')
    value = _field(address['offset'], 8)
    canonical = dict(space=space, offset=f'0x{value:08X}')
    if space == 'segmented':
        segment = _field(address['segment'], 4)
        if value + length > 0x10000:
            raise ValueError('memory.read cannot wrap a 16-bit segment offset')
        canonical['segment'] = f'0x{segment:04X}'
        value += segment << 4
    if value + length > 0xa0000:
        raise ValueError('memory.read is limited to conventional RAM')
    return canonical, value, length


def memory_rpc(session, params, *, source_scope=None):
    """Called under the DOS dispatcher's bounded VM lock and active-process guard."""
    address, value, length = _request(params)
    vm = session.vm
    deadline = _bound(session, vm)
    revision = session_revision(vm)
    identity = revision.snapshot()
    lifetime = session._runtime_lifetime()

    def owners():
        return (session.vm, session.project, session._process, getattr(session, '_channel', None),
                vm.lock, vm.process, vm.qmp, vm.gdb,
                getattr(vm.qmp, 'socket', None), getattr(vm.gdb, 'socket', None),
                vm.session_revision)

    original = owners()

    def check():
        if (any(a is not b for a, b in zip(original, owners(), strict=True))
                or getattr(session, '_dos_async_pending', None) is not None
                or session._runtime_lifetime() != lifetime or revision.snapshot() != identity):
            raise DebuggerError('memory.read owner or revision changed during observation')
        if time.monotonic() >= min(deadline, _bound(session, vm)):
            raise TimeoutError('memory.read exceeded the DOS control deadline')
        session._runtime_admit()

    def read(start, count, space):
        native = session.memory(start, length=count, space=space)
        check()
        if (type(native) is not dict or native.get('context') != 'machine'
                or native.get('space') != space or native.get('address') != hex(start)
                or type(native.get('length')) is not int or native['length'] != count
                or type(native.get('hex')) is not str or len(native['hex']) != count * 2
                or not re.fullmatch('[0-9a-fA-F]+', native['hex'])):
            raise DebuggerError('Incomplete or mismatched native memory.read result')
        return native, bytes.fromhex(native['hex'])

    before = session._runtime_paused()
    check()
    space = 'physical' if address['space'] == 'physical' else 'virtual'
    selected = selected_context(session, before['registers'])
    evidence = {}
    if source_scope is not None and selected is not None:
        raise ValueError('Static DOS memory requires an unpaged real-mode process')
    if selected is None:
        if before['observation_cpu_mode'] != 'real':
            raise ValueError('memory.read requires stopped real mode or a selected V86 DOS process')
        session._runtime_domain(before, value, length, 'linear')
    elif address['space'] == 'segmented' and selected['cpu_mode'] != 'v86':
        raise DebuggerError('Protected-mode stops require explicit linear or physical addresses')
    elif space == 'physical':
        session._runtime_domain(before, value, length, 'physical')
    else:
        def read_ram(start, count):
            # Check page-table reads as well as the mapped bytes before
            # issuing a physical request. Firmware and device holes refuse.
            session._runtime_domain(before, start, count, 'physical')
            return read(start, count, 'physical')[1]

        state = before['registers']['address_state']
        pages, physical = page_witness(state, value, length, read_ram)

    with (source_scope(before) if source_scope is not None else nullcontext()):
        if source_scope is not None:
            check()
        native, data = read(value, length, space)
        if selected is not None and space == 'virtual':
            if data != physical or page_witness(state, value, length, read_ram) != (pages, physical):
                raise DebuggerError('DOS page tables or physical and virtual bytes disagree')
            evidence['page_readback'] = dict(pages=pages, passes=2,
                scope='stopped physical and virtual byte equality only, no retained mapping')
        after = session._runtime_paused()
        check()
        if before != after or selected_context(session, after['registers']) != selected:
            raise DebuggerError('memory.read stopped context changed during observation')
    return dict(identity, address=address, byte_count=length, view='ram',
                sha256=hashlib.sha256(data).hexdigest(),
                data_base64=base64.b64encode(data).decode('ascii'),
                capture_epoch=lifetime['process_epoch'], native_result=native,
                observation_address_context=before['observation_address_context'], **evidence)


def _write_request(params):
    if (type(params) is not dict or set(params) not in (
            {'address', 'expected_sha256', 'data_base64'},
            {'address', 'expected_sha256', 'data_base64', 'view'})):
        raise ValueError('memory.write requires address, expected_sha256 and data_base64')
    encoded = params['data_base64']
    if type(encoded) is not str:
        raise ValueError('memory.write data_base64 must be a base64 string')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('memory.write data_base64 is invalid') from None
    if not 1 <= len(data) <= 65536 or base64.b64encode(data).decode('ascii') != encoded:
        raise ValueError('memory.write requires 1 to 65536 canonical bytes')
    expected = params['expected_sha256']
    if type(expected) is not str or not re.fullmatch('[0-9a-fA-F]{64}', expected):
        raise ValueError('memory.write expected_sha256 must be 64 hexadecimal digits')
    address, value, _ = _request(dict(address=params['address'], length=len(data),
                                      view=params.get('view', 'ram')))
    return address, value, data, expected.lower()


def memory_write_rpc(session, params):
    """One guarded conventional-RAM edit on the original stopped DOS owner."""
    address, value, data, expected_hash = _write_request(params)
    if 'v86_context' in session._process:
        raise ValueError('memory.write requires an unpaged real-mode DOS process')
    before = memory_rpc(session, dict(address=address, length=len(data)))
    if before['sha256'] != expected_hash:
        raise DebuggerError('memory.write expected_sha256 differs from stopped RAM')
    before_bytes = base64.b64decode(before['data_base64'], validate=True)
    vm, owner = session.vm, _owner(session)
    lifetime = session._runtime_lifetime()
    if session.vm is not vm or _owner(session) != owner or lifetime['process_epoch'] != before['capture_epoch']:
        raise DebuggerError('memory.write lost its original stopped owner')
    space = 'physical' if address['space'] == 'physical' else 'virtual'
    try:
        native = session.write_memory(value, data.hex(), expected_hex=before_bytes.hex(), space=space)
        if (type(native) is not dict or native.get('context') != 'machine'
                or native.get('address') != hex(value) or native.get('space') != space
                or native.get('before_hex') != before_bytes.hex()
                or native.get('after_hex') != data.hex()):
            raise DebuggerError('Incomplete native memory.write receipt')
        after = memory_rpc(session, dict(address=address, length=len(data)))
        if (base64.b64decode(after['data_base64'], validate=True) != data
                or after['capture_epoch'] != before['capture_epoch']
                or session.vm is not vm or _owner(session) != owner
                or session._runtime_lifetime() != lifetime):
            raise DebuggerError('memory.write readback or owner changed')
        return dict(session_id=after['session_id'], state_revision=after['state_revision'],
                    state_revision_scope=after['state_revision_scope'], address=address,
                    byte_count=len(data), view='ram', before_sha256=before['sha256'],
                    after_sha256=after['sha256'], capture_epoch=after['capture_epoch'],
                    native_result=native,
                    observation_address_context=after['observation_address_context'])
    except BaseException as error:
        vm._fdisbull_control_quarantine = 'uncertain DOS memory write'
        try:
            vm.close()
        except BaseException as cleanup:
            error.machine_cleanup_error = type(cleanup).__name__
        raise
