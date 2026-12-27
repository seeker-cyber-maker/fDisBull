"""Real, disposable debugger acceptance tests using authored fixture source only."""
from __future__ import annotations
import base64
import hashlib
import importlib
import json
from pathlib import Path
import platform
import struct
import sys
import tempfile


def _require(condition,message):
    if not condition:raise RuntimeError(message)


def _dos_image():
    # Mode 13h, DS=CS, read immediate as data, initialize counter at 0100h.
    # Poll INT 33h; while left held increment counter and save CX/DX at 0102h.
    code=bytes.fromhex('b81300cd100e1fb811118b1e0800891e000190b80300cd33f7c301007404ff060001890e020189160401ebe7')
    header=bytearray(64)
    struct.pack_into('<14H',header,0,0x5a4d,64,2,0,4,0,0xffff,0,0x200,0,0,0,28,0)
    return bytes(header)+code+bytes(512-len(code))


def _dos_test(project,debug,step):
    bp=debug.breakpoint('1000:0012')
    stopped=step('execution breakpoint',lambda:debug.run(timeout_ms=10000))
    _require(stopped['stop']['instruction_completed'] is False,'Execution breakpoint stage mismatch')
    _require(debug.memory('1000:0100',length=2)['hex']=='1111','Authored counter not initialized')
    debug.delete_breakpoint(bp['breakpoint_id'])
    layer=debug.layer_patch('doctor fetch','1000:0012',expected_hex='90',data_hex='40',kind='execute')
    capture=debug.capture_code('1000:0012',length=4)
    step('execution overlay',lambda:debug.trace('overlay-trace.json',count=2,timeout_ms=10000))
    _require(debug.memory('1000:0012',length=1)['hex']=='90','Overlay changed source RAM')
    _require(int(debug.registers()['general']['eax'],16)&0xffff==0x1112,'Alternate INC AX did not execute')
    debug.layers([])
    debug.run(guest_ms=100,timeout_ms=10000,fast_forward=True)
    state=step('native save',lambda:debug.save_state('private.sav'))
    frame=step('screenshot',lambda:debug.screenshot('frame.png',grid=True,grid_step=8))
    watch=debug.breakpoint('1000:0100',access='w',length=2)
    click=step('click with coordinate frame',lambda:debug.click_frame(80,80,name='click.png',grid_step=8,hold_ms=30))
    stopped=step('data watch',lambda:debug.run(timeout_ms=10000,fast_forward=True))
    _require(stopped['stop']['trigger']=='watchpoint' and
             stopped['stop']['registers_stage']=='after-access' and
             stopped['stop']['instruction_completed'] is None,'Expected a post-access DOS watch with completion unreported')
    _require(int.from_bytes(bytes.fromhex(debug.memory('1000:0100',length=2)['hex']),'little')>0x1111,'Click did not increment counter')
    for item in watch['breakpoints']:debug.delete_breakpoint(item['breakpoint_id'])
    trace=step('bounded instruction trace',lambda:debug.trace('trace.json',count=96,timeout_ms=10000))
    _require(trace['metadata']['complete'],'Incomplete authored DOS trace')
    _require(debug.memory('1000:0102',length=4)['hex']=='a0005000','Mouse coordinates were not observed by authored DOS code')
    step('native restore',lambda:debug.load_state(state['artifact']))
    _require(debug.memory('1000:0100',length=2)['hex']=='1111','Native restore did not restore counter')
    return {'frame.png':frame['artifact'],'click.png':click['frame']['artifact'],'trace.json':trace['artifact']},capture


def _rust_dos_pacing(debug):
    """Observe guest batching only. A confirmed ordinary run is a valid fallback."""
    result = debug.run(guest_ms=750, fast_forward=True, timeout_ms=20000)
    _require(result['outcome'] == 'guest_time' and result['fast_forward_requested'] is True
             and result['guest_stop_ns'] >= result['until_ms'] * 1_000_000,
             'Fast request did not reach its deterministic guest target')
    evidence = result['acceleration']
    method = evidence['method']
    receipt = dict(method=method, guest_ms=750, speed_measured=False)
    if method == 'ordinary':
        _require(evidence.get('reason') and result['fast_forward_effective'] is False,
                 'Ordinary pacing fallback lacks a reason or claims acceleration')
        return dict(receipt, fallback=evidence['reason'], batching_observed=False)
    batch = evidence['batching']
    if method == 'native_fast_resume':
        stop = result['status']['stop']
        _require(evidence['verified_transfers'] == 0 and stop['reason'] == 'time'
                 and evidence['owner_stop_seq'] == stop['seq'] and evidence['pacing_evidence'] == 'native_batches'
                 and batch['activated_batches'] == batch['released_batches'] > 0
                 and batch['external_batches'] == 0 and batch['advanced_ns'] > 0
                 and evidence['native_toggle'] and batch['observed'] and batch['complete']
                 and result['fast_forward_effective'],
                 'Incomplete native fast resume evidence')
        return dict(receipt, batching_observed=True, complete=True, verified_transfers=0,
                    owner_stop_seq=stop['seq'], **stop['fast_resume'])
    _require(method == 'profile_worker' and evidence['worker_reaped'] is True
             and evidence['verified_transfers'] == 2 and evidence['worker_stop']['reason'] == 'time'
             and result['status']['stop']['reason'] == 'load'
             and batch['observed'] is result['fast_forward_effective']
             and batch['observed'] is (batch['complete'] and batch['consecutive'] >= 2),
             'Inconsistent worker transfer or guest batching evidence')
    return dict(receipt, batching_observed=batch['observed'], complete=batch['complete'],
                consecutive=batch['consecutive'], worker_reaped=True, verified_transfers=2)


def _rust_dos_counter_access(debug, *, native=False):
    # At 000A, MOV BX,[0008] reads the immediate of MOV AX,1111h. Seed
    # [0100] to make the following MOV [0100],BX a same-value store.
    point = debug.breakpoint('1000:000a')
    stop = debug.run(guest_ms=1000, timeout_ms=10000)
    _require(stop.get('breakpoint_id') == point['breakpoint_id'] and debug.registers()['ip'] == '000A',
             'Did not reach the counter source read')
    debug.delete_breakpoint(point)
    debug.write_memory('1000:0100', '1111', expected_hex='0000')
    accesses = []
    for mode, offset, site, end in [('r', 8, 10, 14), ('w', 256, 14, 18)]:
        view = 'native' if native else 'instruction'
        point = debug.breakpoint(f'1000:{offset:04x}', length=2, access=mode, view=view)
        overlap = None
        if native and debug._native_feature('run_data_multi_v1'):
            overlap = debug.breakpoint(f'1000:{offset+1:04x}', access='rw', view='native')
        result = debug.run(timeout_ms=10000)
        event = result['stop_reason']['data_access']
        regs = debug.registers()
        _require(result['outcome'] == 'breakpoint' and result['breakpoint_id'] == point['breakpoint_id']
                 and result['steps'] == 1 and event['native_fetch'] is True and not event['hardware_bus_observed']
                 and int(event['project_instruction'], 16) == 0x10000 + site
                 and (event['length'], event['access']) == (2, mode)
                 and event['before_hex'] == event['after_hex'] == '1111' and event['changed'] is False
                 and int(regs['ip'], 16) == end and regs['bx'] == '1111',
                 f'Unverified counter {mode} at {site:04X}')
        if native:
            transfer = event['native_data_access']
            _require(transfer['linear'] == int(regs['segments']['ds'], 16)*16 + offset
                     and transfer['value'] == 0x1111 and transfer['access'] == mode
                     and result['native_data_watch']['verified'] and result['native_stop']['reason'] == 'data_access',
                     'Missing native range evidence')
            matches = result['stop_reason']['breakpoint_ids']
            if overlap:
                _require(matches == [point['breakpoint_id'], overlap['breakpoint_id']]
                         and [m['index'] for m in result['native_data_watch']['matches']] == [0, 1],
                         'Missing or misordered overlapping data stop')
                debug.delete_breakpoint(overlap)
            accesses.append(dict(transfer, project_instruction=event['project_instruction'], matched_points=len(matches)))
        else:
            _require(event['mnemonic'] == 'MOV' and (event['segment'], event['offset']) == ('ds', offset),
                     'Unexpected decoded counter access')
            accesses.append({k: event[k] for k in ('project_instruction', 'access', 'segment', 'offset', 'length',
                                                   'before_hex', 'after_hex', 'changed', 'native_fetch')})
        debug.delete_breakpoint(point)
    return dict(view=view, hardware_bus_observed=False, seeded_counter_hex='1111', accesses=accesses)


def _rust_dos_native_overlay(debug):
    debug.layer_patch('doctor native MOV', '1000:0000', expected_hex='b81300', data_hex='b83412', kind='execute')
    result = debug.step(1, timeout_ms=10000)
    change, = result['substitutions']
    after = debug.registers()
    _require(result['completed'] and result['native_steps'] == 1 and change['native_fetch'] is True
             and change['fetch']['verified'] is True and change['fetch']['substitution'] is True
             and (after['ip'], after['ax']) == ('0003', '1234')
             and debug.memory('1000:0000', length=3)['hex'] == 'b81300',
             'Expected one native replacement MOV with unchanged guest RAM')
    debug.layers([])
    return dict(ram_bytes='b81300', execution_bytes='b83412', ax=after['ax'], fetch=change['fetch'])


def _rust_dos_native_draw(debug):
    debug.timeline_start(max_frames=2)
    try:
        frame = debug.timeline_advance()['frames'][0]['native_frame']
        draw = frame['draw_observation']['native_draw']
        _require(frame['sampling'] == 'next_draw' and draw['to'] == draw['from'] + 1
                 and frame['exact_renderer_boundary'] is False,
                 'Expected an operation-bound native draw stop')
        return dict(draw=draw, frame_sha256=frame['first_observed']['frame_sha256'],
                    exact_renderer_boundary=False)
    finally:
        if not debug.closed:
            debug.timeline_stop()


def _rust_dos_native_retrace(debug):
    # Once mode 13h is stable this program polls the mouse, leaving
    # the same image displayed. A timed latch can still be observed.
    _require(debug.run(guest_ms=100, timeout_ms=10000)['outcome'] == 'guest_time',
             'Could not reach the stationary VGA picture')
    row, = debug.advance_frames(1, sampling='retrace')['frames']
    receipt = row['retrace']
    _require(row['sampling'] == 'retrace' and receipt['single'] is True
             and receipt['to']['seq'] == receipt['from']['seq'] + 1
             and receipt['to']['edge_ns'] <= receipt['to']['observed_ns'] <= row['guest_stop_ns']
             and row['exact_renderer_boundary'] is False, 'Invalid timed VGA latch')
    return dict(retrace=receipt, draw_count_advanced=row['draw_count_advanced'],
                frame_sha256=row['frame_sha256'], exact_renderer_boundary=False)


def _rust_dos_native_render(debug):
    _require(debug.run(guest_ms=100, timeout_ms=10000)['outcome'] == 'guest_time',
             'Could not reach the stationary VGA picture')
    row, = debug.advance_frames(1, sampling='render')['frames']
    picture = row['completed_render']
    _require(row['sampling'] == 'render' and row['retrace']['single'] is True
             and picture['stage'] == 'requested_debug_composition'
             and picture['host_present_observed'] is False
             and picture['op'] == row['op'] and picture['sha256'] == row['frame_sha256']
             and picture['latch_seq'] == row['retrace']['to']['seq'],
             'Completed debugger composition did not match the requested pause')
    return picture


def _rust_dos_substitution(debug):
    before = debug.registers()
    _require((before['ip'], before['ax']) == ('0012', '1111'), 'Expected the original NOP boundary')
    debug.layer_patch('doctor paused INC', '1000:0012', expected_hex='90', data_hex='40', kind='execute')
    result = debug.step(1, timeout_ms=10000)
    change, = result['substitutions']
    after = debug.registers()
    native = debug._native_feature('step_fetch_integer_v1')
    _require(result['completed'] and result['native_steps'] == int(native) and change['native_fetch'] is native
             and change['ram_bytes'] == '90' and change['execution_bytes'] == '40'
             and change['patch_bytes_written'] == change['guest_ram_bytes_written'] == 0
             and (after['ip'], after['ax']) == ('0013', '1112')
             and debug.memory('1000:0012', length=1)['hex'] == '90',
             'Execute substitution did not advance AX and IP while preserving RAM')
    debug.layers([])
    return dict(method='native_fetch' if native else 'paused_substitution', native_fetch=native,
                project_address=change['project_address'],
                ram_bytes='90', execution_bytes='40', ax_before=before['ax'], ax_after=after['ax'])


def _rust_dos_wide_watch(debug):
    # Offset 0100 straddles the 4+2 byte native parts of this six-byte range.
    watch = debug.watchpoint('1000:00fd', length=6)
    result = debug.run(guest_ms=1000, timeout_ms=10000)
    change = result['stop_reason']['range_change']
    _require(result['outcome'] == 'watchpoint' and result['watchpoint_id'] == watch['watchpoint_id']
             and debug.registers()['ip'] == '0012' and change['changed_offsets'] == [3, 4]
             and change['before_hex'] == '000000000000' and change['after_hex'] == '000000111100'
             and len(change['rearmed']) == 1 and change['hardware_bus_observed'] is False,
             'Expected a coalesced value change across the counter word')
    debug.delete_watchpoint(watch)
    return dict(observation='coalesced_value_change', project_address=watch['project_address'],
                **{k: change[k] for k in ('length', 'before_hex', 'after_hex', 'changed_offsets', 'hardware_bus_observed')})


def _rust_dos_video_step(debug):
    # The unchanged MZ entry starts with MOV AX,0013 / INT 10h / PUSH CS.
    # Keep PUSH CS pending so both SS and the entire ESP remain comparable.
    move = debug.step(mode='into', timeout_ms=10000)
    before = debug.registers()
    _require(move['outcome'] == 'step' and move['completed'] and move['steps'] == 1
             and before['project_address'] == '0x10003' and before['ax'] == '0013',
             'Video mode selection did not stop at the authored INT 10h')
    over = debug.step(mode='over', timeout_ms=10000)
    after = debug.registers()
    _require(over['outcome'] == 'step' and over['completed'] and over['steps'] == 1
             and over['native_fetch'] and over['execution_bytes'] == 'cd10'
             and over['icount_delta'] > 0 and over['fallthrough_ip'] == 5
             and after['project_address'] == '0x10005'
             and all(before[k] == after[k] for k in ('cs', 'ss', 'esp')),
             'Expected the INT 10h continuation with an unchanged stack')
    return dict(instruction=over['execution_bytes'], native_fetch=True, icount_delta=over['icount_delta'],
                before=before['project_address'], after=after['project_address'], stack_preserved=True)


def _rust_dos_vga_samples(debug, screenshot):
    # The program clears the screen on entering mode 13h and writes no
    # pixels in its idle loop. Compare guest bytes and the capture separately.
    samples = debug.frame_probe([[0, 0], [319, 199]], cell_grid=[320, 200], mode13h=True)
    meta, plane = screenshot['metadata'], samples['mode13h']
    _require(all(samples[k] == meta[k] for k in ('state_revision', 'mode_id', 'frame_id', 'frame_sha256'))
             and [p['vram_offset'] for p in samples['samples']] == [0, 63999]
             and all(p['vram_byte'] == 0 and p['rgb'] == [0, 0, 0] for p in samples['samples'])
             and plane['sha256'] == hashlib.sha256(bytes(64000)).hexdigest(),
             'Paused VGA memory or screenshot differs from the cleared video fixture')
    return dict(vram_sha256=plane['sha256'], frame_sha256=samples['frame_sha256'],
                samples=samples['samples'], dac=plane['dac'], frame_relation=plane['frame_relation'])


def _rust_dos_test(debug, step, report):
    # The MZ program above stores 1111h before the NOP at 0012h, followed by
    # MOV AX,3 at 0013h. Observe the next PC separately from the fetch trace.
    report['limitations'] = {
        'trace': 'Fetch observations alone do not establish instruction completion',
        'checkpoint': 'Strict restore requires unchanged mounted files and does not roll back disk writes',
        'not_exercised': ['native fetch overlays', 'hardware bus watchpoints', 'game compatibility'],
    }

    from .rust_dos_transfer import snapshot

    def save_entry():
        return snapshot(debug.probe), debug.save_state('entry.sav')

    entry, saved = step('save pristine program entry', save_entry)

    def restore_entry():
        debug.load_state(saved['artifact'], expected_sha256=saved['sha256'])
        _require(snapshot(debug.probe) == entry and not debug.layers()['active'],
                 'Entry CPU, guest clock, conventional RAM or active layers differ after restore')

    report['pacing'] = step('deterministic fast request and guest batching', lambda: _rust_dos_pacing(debug))
    step('restore entry after pacing', restore_entry)
    if debug.native_extensions:
        features = report['capabilities']['native_features']
        checked = []
        report['native_extensions'] = dict(negotiated=features, exercised=checked)
        if 'deterministic_fast_resume' in features:
            _require(report['pacing']['method'] == 'native_fast_resume', 'Native pacing was advertised but unused')
            checked.append('deterministic_fast_resume')
        if 'step_fetch_accumulator_v1' in features:
            report['native_extensions']['overlay'] = step('native MOV fetch and unchanged RAM',
                                                        lambda: _rust_dos_native_overlay(debug))
            report['limitations']['not_exercised'].remove('native fetch overlays')
            step('restore entry after native overlay', restore_entry)
            checked.append('step_fetch_accumulator_v1')
        if 'next_draw' in features:
            report['native_extensions']['draw'] = step('native draw stop', lambda: _rust_dos_native_draw(debug))
            step('restore entry after native draw', restore_entry)
            checked.append('next_draw')
        if 'next_retrace_v1' in features:
            report['native_extensions']['retrace'] = step('timed VGA latch', lambda: _rust_dos_native_retrace(debug))
            step('restore entry after timed latch', restore_entry)
            checked.append('next_retrace_v1')
        if 'next_render_v1' in features:
            report['native_extensions']['render'] = step('requested debugger composition',
                                                        lambda: _rust_dos_native_render(debug))
            step('restore entry after requested composition', restore_entry)
            checked.append('next_render_v1')
        if 'run_data_range_v1' in features:
            report['native_extensions']['range'] = step('native read and same-value store',
                                                       lambda: _rust_dos_counter_access(debug, native=True))
            step('restore entry after native data accesses', restore_entry)
            checked.append('run_data_range_v1')
            if 'run_data_multi_v1' in features:
                checked.append('run_data_multi_v1')
    report['video_step'] = step('step over BIOS video mode selection', lambda: _rust_dos_video_step(debug))
    step('restore entry after BIOS video step', restore_entry)
    report['counter_access'] = step('checked counter read and same-value store', lambda: _rust_dos_counter_access(debug))
    method = 'native execute substitution' if debug._native_feature('step_fetch_integer_v1') else 'paused execute substitution'
    report['substitution'] = step(method, lambda: _rust_dos_substitution(debug))
    if debug.native_extensions:
        if report['substitution']['native_fetch']:
            checked.append('step_fetch_integer_v1')
        report['native_extensions']['not_exercised'] = sorted(set(features) - set(checked))
    step('restore entry after substitution', restore_entry)
    report['wide_watch'] = step('split counter value-change watch', lambda: _rust_dos_wide_watch(debug))
    step('restore entry before original trace checks', restore_entry)

    def reach_counter():
        point = debug.breakpoint('1000:0012')
        stop = debug.run(guest_ms=1000, timeout_ms=10000)
        _require(stop['outcome'] == 'breakpoint' and debug.registers()['ip'] == '0012',
                 'Expected the authored NOP execution breakpoint')
        _require(debug.memory('1000:0100', length=2)['hex'] == '1111', 'Counter not initialized')
        debug.delete_breakpoint(point['breakpoint_id'])

    step('execution breakpoint and guest counter', reach_counter)
    capture = step('capture RAM code', lambda: debug.capture_code('1000:0012', length=4, view='ram'))
    state = step('native save', lambda: debug.save_state('private.sav'))

    def trace_counter():
        result = debug.trace('trace.json', count=2, timeout_ms=10000)
        _require(result['metadata']['complete'] and result['metadata']['projection_counts'] == {'verified': 2},
                 'Expected two verified project instructions')
        registers = debug.registers()
        _require(registers['ip'] == '0016' and registers['ax'] == '0003', 'Unexpected state after MOV AX,3')
        return result

    trace = step('bounded instruction trace', trace_counter)

    def edit():
        debug.write_memory('1000:0100', '2222', expected_hex='1111')
        _require(debug.memory('1000:0100', length=2)['hex'] == '2222', 'RAM edit not visible')

    step('guarded RAM edit and readback', edit)

    def restore():
        debug.load_state(state['artifact'], expected_sha256=state['sha256'])
        _require(debug.registers()['ip'] == '0012' and debug.memory('1000:0100', length=2)['hex'] == '1111',
                 'Native restore failed to recover the program counter and RAM')

    step('native restore', restore)
    report['native_state_restored'] = True
    def advance():
        result = debug.run(guest_ms=100, timeout_ms=10000)
        _require(result['outcome'] == 'guest_time' and result['deterministic']
                 and result['guest_elapsed_ms'] > 0, 'Guest time did not advance')
        _require(debug.memory('1000:0100', length=2)['hex'] == '1111', 'Counter changed without input')

    step('deterministic guest time', advance)
    frame = step('screenshot', lambda: debug.screenshot('frame.png'))
    report['mode13h'] = step('VGA memory and display samples', lambda: _rust_dos_vga_samples(debug, frame))

    def mouse():
        click = debug.click_frame(80, 80, name='click.png', grid_step=8, hold_ms=30)
        result = debug.run(guest_ms=150, timeout_ms=10000)
        _require(result['outcome'] == 'guest_time', 'Mouse observation stopped early')
        _require(debug.input_result(click['click']['op'])['delivered'], 'Mouse operation not delivered')
        observed = debug.memory('1000:0100', length=6)['hex']
        counter, x, y = struct.unpack('<HHH', bytes.fromhex(observed))
        report['mouse_observation'] = dict(counter=counter, guest_xy=[x, y], screenshot_xy=[80, 80])
        _require(counter != 0x1111 and (x, y) == (80, 40), 'Unexpected guest mouse data: ' + observed)
        return click['frame']

    click = step('guest INT 33h click and coordinates', mouse)
    return {'frame.png': frame['artifact'], 'click.png': click['artifact'], 'trace.json': trace['artifact']}, capture


def _pe_test(project,debug,exports,step):
    debug.breakpoint(exports['checkpoint'])
    stopped=step('execution breakpoint',lambda:debug.run(timeout_ms=60000))
    _require(stopped['outcome']=='breakpoint','Authored PE did not reach GUI checkpoint')
    state=step('native save',lambda:debug.save_state('private.sav'))
    frame=step('screenshot',lambda:debug.screenshot('frame.png',grid=True,grid_step=8))
    debug.layer_patch('doctor increment','0x%x'%(exports['experiment_value']+1),expected_hex='01000000',data_hex='03000000',kind='execute')
    capture=debug.capture_code(exports['experiment_value'],length=6)
    watch=debug.breakpoint(exports['counter'],access='rw',length=4)
    click=step('click with coordinate frame',lambda:debug.click_frame(80,80,name='click.png',grid_step=8))
    stopped=step('data watch',lambda:debug.run(timeout_ms=60000))
    _require(stopped['stop']['trigger']=='watchpoint' and stopped['stop']['instruction_completed'] is False,'Expected a pre-access PE watch')
    _require(debug.memory(exports['counter'],length=4)['hex']=='07000000','PE watch must stop before access')
    debug.delete_breakpoint(watch['breakpoint_id'])
    _require(debug.run(timeout_ms=60000)['outcome']=='breakpoint','PE did not reach post-click checkpoint')
    _require(debug.memory(exports['counter'],length=4)['hex']=='0a000000','Alternate increment did not execute')
    _require(debug.memory(exports['experiment_value'],length=6)['hex']=='b801000000c3','Overlay changed PE source RAM')
    trace=step('bounded instruction trace',lambda:debug.trace('trace.json',count=4,timeout_ms=20000))
    _require(trace['metadata']['complete'],'Incomplete PE trace')
    step('guarded memory editing',lambda:debug.write_memory(exports['counter'],'29000000',expected_hex='0a000000'))
    step('native restore',lambda:debug.load_state(state['artifact']))
    _require(debug.memory(exports['counter'],length=4)['hex']=='07000000','PE native restore did not restore counter')
    _require(debug.layers()['active']==[],'PE native restore did not restore layer stack')
    return {'frame.png':frame['artifact'],'click.png':click['frame']['artifact'],'trace.json':trace['artifact']},capture


def doctor(*,backend,executable,kernel=None,initramfs=None,output=None,boot_timeout_ms=240000,native_extensions=False,
           qemu_transport=None,qemu_firmware=None,freedos_runtime=None,dos_mcopy=None,qemu_checkpoint_tool=None):
    """No user target is accepted. Output contains JSON/PNG only; private DB/state are temporary."""
    if type(native_extensions) is not bool or (native_extensions and backend != 'rust-dos'):
        raise ValueError('native_extensions requires a Boolean and the Rust-DOS backend')
    if backend=='qemu-dos':
        if kernel is not None or initramfs is not None:
            raise ValueError('Native QEMU doctor boots its authored image without a kernel/initramfs')
        from .qemu_doctor import doctor_qemu
        return doctor_qemu(executable=executable,output=output,boot_timeout_ms=boot_timeout_ms,
                           qemu_transport='unix' if qemu_transport is None else qemu_transport,
                           qemu_firmware=qemu_firmware,freedos_runtime=freedos_runtime,
                           dos_mcopy=dos_mcopy,qemu_checkpoint_tool=qemu_checkpoint_tool)
    if any(v is not None for v in (freedos_runtime, dos_mcopy, qemu_checkpoint_tool)):
        raise ValueError('FreeDOS doctor inputs require backend=qemu-dos')
    if qemu_transport is not None or qemu_firmware is not None:
        raise ValueError('Doctor qemu_transport and qemu_firmware require backend=qemu-dos')
    if backend not in ('dosbox','dosbox-qemu','wine-qemu','rust-dos'):
        raise ValueError('Doctor supports dosbox, dosbox-qemu, qemu-dos, wine-qemu and rust-dos; other backends lack this authored self-test')
    destination=None
    if output is not None:
        destination=Path(output).expanduser().resolve()
        destination.mkdir(parents=True,exist_ok=False)
    from . import __version__
    report={'format':'fdisbull-doctor-1','version':__version__,'backend':backend,'status':'running',
            'python':platform.python_version(),'platform':sys.platform,'architecture':platform.machine(),
            'checks':[],'native_state_restored':False,'artifacts':{},
            'scope':'Authored disposable target; finite debugger acceptance; no game compatibility or timing parity claim'}
    def step(name,action):
        check={'name':name,'status':'running'};report['checks'].append(check)
        try:value=action()
        except Exception as error:
            check.update(status='failed',error=type(error).__name__+': '+str(error));raise
        check['status']='passed';return value
    try:
        def dependencies():
            modules={};failures=[]
            for name in ('capstone','iced_x86','lief','PIL'):
                try:
                    module=importlib.import_module(name)
                    modules[name]={'status':'available','version':getattr(module,'__version__',None)}
                except (ImportError,OSError) as error:
                    modules[name]={'status':'failed','error':type(error).__name__+': '+str(error)}
                    failures.append(name)
            report['dependencies']=modules
            _require(not failures,'Missing or unusable dependencies: '+', '.join(failures))
            from .decoder import decode
            _require(decode(b'\x90',0x1000,'x86',16)['mnemonic']=='nop','Native decoder did not decode NOP')
        step('genuine dependencies and native decoding',dependencies)
        def inputs():
            names={'executable':executable}
            if backend=='rust-dos' and (kernel is not None or initramfs is not None):
                raise ValueError('Rust-DOS doctor does not accept QEMU kernel or initramfs')
            if backend in ('dosbox-qemu','wine-qemu'):names.update(kernel=kernel,initramfs=initramfs)
            if any(value is None for value in names.values()):raise ValueError('QEMU doctor requires kernel and initramfs')
            result={}
            for name,value in names.items():
                with Path(value).expanduser().open('rb') as stream:result[name]=hashlib.file_digest(stream,'sha256').hexdigest()
            return result
        report['input_sha256']=step('backend inputs',inputs)
        with tempfile.TemporaryDirectory(prefix='fdisbull-doctor-',dir=None if backend=='rust-dos' else '/tmp') as private:
            root=Path(private);exports=None
            if backend=='wine-qemu':
                from .wine_rpc import WineQemuRPC
                def authored_image():
                    rpc=WineQemuRPC(executable,kernel,initramfs,boot_timeout_ms=boot_timeout_ms)
                    try:return rpc.call('selftest.image',timeout_ms=30000)
                    finally:rpc.close()
                image=step('compile and retrieve fixed authored source',authored_image)
                raw=base64.b64decode(image['data_base64'],validate=True)
                from .wine_runtime import resources
                _require(hashlib.sha256(raw).hexdigest()==image['sha256'],'Authored PE image hash mismatch')
                _require(hashlib.sha256(resources()['opt/fdisbull/selftest.c'].read_bytes()).hexdigest()==image['source_sha256'],'Authored PE source mismatch')
                binary=root/'SELFTEST.exe';binary.write_bytes(raw)
                import lief
                parsed=lief.PE.parse(str(binary));base=parsed.optional_header.imagebase
                exports={e.name:base+e.address for e in parsed.get_export().entries}
            else:
                game=root
                if backend=='rust-dos':
                    # Strict restore checks the drive. Keep the changing DB outside it.
                    game=root/'game'
                    game.mkdir()
                binary=game/'SELFTEST.EXE';binary.write_bytes(_dos_image())
            report['authored_target_sha256']=hashlib.sha256(binary.read_bytes()).hexdigest()
            from .project import Project
            database=root/'private.fdb'
            with Project.create(database,binary) as project:
                project.analyze(start=exports['checkpoint'] if exports else None,max_instructions=128)
                options=dict(backend=backend)
                if backend=='rust-dos':
                    options.update(deterministic=True,boot_timeout_ms=boot_timeout_ms,native_extensions=native_extensions)
                elif backend!='dosbox':options.update(kernel=kernel,initramfs=initramfs,boot_timeout_ms=boot_timeout_ms)
                with step('launch authored target',lambda:project.debugger(executable,binary.parent,**options)) as debug:
                    status=debug.status()
                    report['capabilities']=status['capabilities'] if backend=='rust-dos' else debug.rpc.capabilities
                    report['observation_contract']=status['semantics']
                    if backend=='rust-dos':
                        artifacts,capture=_rust_dos_test(debug,step,report)
                    else:
                        artifacts,capture=(_pe_test(project,debug,exports,step) if exports else _dos_test(project,debug,step))
                        report['native_state_restored']=True
                report['temporal_promotion']=step('offline temporal interpretation',lambda:project.debug_promote_code(capture['artifact'],max_instructions=32))
            with Project(database) as project:
                def export():
                    for name,identifier in artifacts.items():
                        path=(destination or root)/name
                        project.debug_export(identifier,path)
                        data=path.read_bytes();report['artifacts'][name]={'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}
                    trace=json.loads(((destination or root)/'trace.json').read_text())
                    _require(trace['events'] and 'observation' in trace['events'][0],'Trace lacks normalized observations')
                step('restart and export stored evidence',export)
            _require(hashlib.sha256(binary.read_bytes()).hexdigest()==report['authored_target_sha256'],'Authored input mutated')
        report['status']='passed'
    except Exception as error:
        report['status']='failed'
        if not report['checks'] or report['checks'][-1]['status']!='failed':
            report['checks'].append({'name':'acceptance assertions','status':'failed','error':type(error).__name__+': '+str(error)})
    if destination:(destination/'receipt.json').write_text(json.dumps(report,indent=2)+'\n')
    return report
