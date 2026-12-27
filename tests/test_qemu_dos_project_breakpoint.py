"""Static DOS addresses are explicit. The native alias always uses live RAM."""
from copy import deepcopy
import pytest
from fdisbull.debug_errors import DebuggerError
from test_qemu_dos_async_resume import owned
from test_qemu_register_rpc import mapped_registers


@pytest.fixture
def source(mapped_registers):
    o = mapped_registers
    o.session.project.analyze(max_instructions=16)
    o.base = o.session.project.regions(1)[0].start
    assert o.base != 0x20100
    return o


@pytest.mark.parametrize('selector', ['linear', 'split', 'segmented'])
@pytest.mark.parametrize('once', [False, True])
def test_verified_static_instruction_maps_to_the_runtime_cs_and_ip(source, selector, once):
    s, p = source.session, source.peer
    cs = (source.base-0x100)//16
    params = {'linear':dict(address=source.base+1), 'split':dict(address=hex(source.base+1), cs=cs),
              'segmented':dict(address=f'{cs:04X}:0101')}[selector]
    point = s.breakpoint(view='static', once=once, **params)
    key = point['breakpoint_id']
    assert point['project_address'] == hex(source.base+1) and point['project_cs'] == f'0x{cs:04X}'
    assert point['bytes_verified'] and point['runtime_bytes'] == 'b8254c'
    assert point['instruction_context'] == f'x86:16:little:cs={cs:04x}' and point['once'] is once
    assert point['address'] == '0x20101' and point['length'] == 1 and key.startswith('bp-')
    assert s.breakpoints[key]['address'] == 0x20101 and p.requests == ['Z1,20101,1']
    assert source.register_reads == 1
    listing = next(row for row in s.call('breakpoints.list')['breakpoints'] if row['breakpoint_id'] == key)
    assert listing['project_address'] == hex(source.base+1) and listing['rpc_address']['segment'] == '0x2000'
    assert listing['rpc_address']['offset'] == '0x00000101' and listing['once'] is once
    assert s.call('breakpoints.delete', {'breakpoint_id':key})['deleted']
    assert p.requests[-1] == 'z1,20101,1'


def test_default_machine_breakpoint_does_not_translate_a_project_address(source):
    s, p = source.session, source.peer
    point = s.breakpoint(source.base)
    assert point['address'] == hex(source.base) and 'project_address' not in point
    assert not p.reads and not source.register_reads
    s.delete_breakpoint(point['breakpoint_id'])


@pytest.mark.parametrize('access,kind', [('w', 2), ('r', 3), ('rw', 4)])
def test_project_range_has_one_detachable_alias_and_no_instruction_requirement(source, access, kind):
    s, p = source.session, source.peer
    p.ram[0x20102] ^= 0x20
    data = s.breakpoint(source.base+2, view='static', access=access, length=4)
    key = data['breakpoint_id']
    assert len(data['breakpoints']) == 1 and data['breakpoints'][0]['breakpoint_id'] == key
    assert data['length'] == 4 and not data['bytes_verified']
    assert data['address'] == '0x20102' and data['project_address'] == hex(source.base+2)
    assert p.requests == [f'Z{kind},20102,4']
    for offset in (2, 3, 5):
        with pytest.raises(ValueError, match='overlap|Overlap'):
            s.breakpoint(0x20100+offset, access='rw')
        with pytest.raises(ValueError, match='overlap|Overlap'):
            s.call('breakpoints.create', {'kind':'w', 'address':dict(space='linear', offset=f'0x{0x20100+offset:08X}')})
    direct = s.breakpoint(0x20101, access='w')
    s.delete_breakpoint(direct['breakpoint_id'])
    s.delete_breakpoint(key)
    assert p.requests[-1] == f'z{kind},20102,4'
    with pytest.raises(ValueError):
        s.call('breakpoints.delete', dict(breakpoint_id=key))


@pytest.mark.parametrize('kind', ['direct', 'rpc', 'user'])
def test_later_range_cannot_enclose_an_existing_watch(source, kind):
    s, p = source.session, source.peer
    if kind == 'direct':
        s.breakpoint(0x20104, access='r')
    elif kind == 'rpc':
        s.call('breakpoints.create', dict(kind='rw', address=dict(space='linear', offset='0x00020104')))
    else:
        s.breakpoint(source.base+4, view='static', access='r')
    with pytest.raises(ValueError, match='overlap|Overlap'):
        s.breakpoint(source.base+2, view='static', length=4, access='w')
    assert len(p.requests) == 1


@pytest.mark.parametrize('fault', ['outside', 'split', 'cross-end', 'changed', 'not-code', 'layer',
                                   'identity', 'no-image', 'wrong-cs', 'v86', 'mcb', 'psp', 'epoch', 'version'])
def test_unproven_static_site_never_arms(source, fault):
    s, p = source.session, source.peer
    params = dict(address=source.base+1, view='static')
    if fault == 'outside':
        params['address'] = source.base-1
    elif fault == 'split':
        ranges = s._process['source_mapping']['live_ranges']
        ranges[0]['length'] = 2
        ranges.append(dict(runtime_address=0x20102, project_address=source.base+2, length=4))
    elif fault == 'cross-end':
        params.update(access='r', length=6)
    elif fault == 'changed':
        p.ram[0x20102] ^= 1
    elif fault == 'not-code':
        params['address'] = source.base+2
    elif fault == 'layer':
        s._layer_active = ['stopped']
    elif fault == 'identity':
        s._process['source_mapping']['runtime_base'] += 16
    elif fault == 'no-image':
        s._process['source_mapping']['live'] = False
    elif fault == 'wrong-cs':
        params['cs'] = 0xfffe
    elif fault == 'v86':
        s._process['v86_context'] = {'cpu_mode':'v86'}
    elif fault == 'mcb':
        p.ram[0x1fff1] ^= 1
    elif fault == 'psp':
        p.ram[0x20016] ^= 1
    elif fault == 'epoch':
        s._runtime_epoch += '-stale'
    elif fault == 'version':
        s.metadata['version_sha256'] = 'a'*64
    before = deepcopy(s.breakpoints)
    with pytest.raises((ValueError, DebuggerError)):
        s.breakpoint(**params)
    assert s.breakpoints == before and not p.requests and not s.closed


@pytest.mark.parametrize('params', [
    dict(view='wrong'), dict(view=True), dict(view=None), dict(cs=0x2000, view='native'),
    dict(once=1), dict(access='rw', once=True), dict(access='x', length=2), dict(length=True),
    dict(access='w', length=257), dict(access='rw', length=0), dict(access='read'), dict(address=True),
])
def test_static_argument_errors_before_launch_io(source, params):
    options = dict(address=source.base, view='static')
    options.update(params)
    with pytest.raises(ValueError):
        source.session.breakpoint(**options)
    assert not source.register_reads and not source.peer.reads and not source.peer.requests


@pytest.mark.parametrize('when', ['guard', 'query'])
@pytest.mark.parametrize('fault', ['code', 'layer', 'version'])
def test_final_static_admission_follows_earlier_operation_callbacks(source, when, fault):
    s, p = source.session, source.peer
    def change():
        if fault == 'code':
            p.ram[0x20102] ^= 1
        elif fault == 'layer':
            s._layer_active = ['late-layer']
        else:
            s.version = dict(s.version, id=2)
        p.on_query = None
    def guard(name):
        if name == 'breakpoint':
            if when == 'guard':
                change()
            else:
                p.on_query = change
    s.vm.operation_guard = guard
    before = deepcopy(s.breakpoints)
    original = s.version
    try:
        with pytest.raises((ValueError, DebuggerError)):
            s.breakpoint(source.base+1, view='static')
        assert s.breakpoints == before and not p.requests and not s.closed
    finally:
        s.version = original


@pytest.mark.parametrize('what', ['record', 'binding', 'map', 'address'])
@pytest.mark.parametrize('action', ['create', 'delete'])
def test_a_second_control_change_must_keep_the_first_exact_alias(source, what, action):
    s, p = source.session, source.peer
    key = s.breakpoint(source.base, view='static')['breakpoint_id']
    other = s.breakpoint(source.base+1, view='static')['breakpoint_id'] if action == 'delete' else None
    previous = list(p.requests)
    bindings = s.vm._dos_rpc_points
    def swap():
        if what == 'record':
            s.breakpoints[key] = deepcopy(s.breakpoints[key])
        elif what == 'binding':
            bindings[key] = dict(bindings[key])
        elif what == 'map':
            s.vm._dos_rpc_points = dict(bindings)
        else:
            bindings[key]['address']['offset'] = '0x00000101'
        p.on_query = None
    def guard(name):
        if name in ('breakpoint', 'delete_breakpoint'):
            p.on_query = swap
    if action == 'create':
        s.vm.operation_guard = guard
    else:
        p.on_query = swap
    with pytest.raises((ValueError, DebuggerError)):
        if action == 'create':
            s.breakpoint(source.base+1, view='static')
        else:
            s.call('breakpoints.delete', dict(breakpoint_id=other))
    assert p.requests == previous and key in s.breakpoints and not s.closed
