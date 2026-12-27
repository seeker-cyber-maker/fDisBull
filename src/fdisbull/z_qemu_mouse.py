"""Explicit source-frame and observed INT 33h controls for the retained DOS guest."""
import time

from .qemu_coordinate_click import validate_coordinate_click
from .screenshot_grid import cell_center


def available(session):
    caps = session.capabilities
    return caps.get('scene_click') is True and caps.get('video_frame_control') is True


def raster(session, *, op, timeout_ms=5000):
    """Advance only on an explicit request. Keep stream ownership private."""
    operations = {'start': session.video_frame_start, 'observe': session.video_frame_observe,
                  'advance': session.video_frame_advance, 'stop': session.video_frame_stop}
    if type(op) is not str or op not in operations:
        raise ValueError('Choose start, observe, advance or stop')
    if not available(session):
        raise ValueError('QEMU source frames need the precise retrace profile and a supported DOS guest')
    owner, run = session.vm, session.run_id
    result = operations[op](timeout_ms=timeout_ms)
    if session.vm is not owner or session.run_id != run or result['run'] != run:
        raise ValueError('Source frame belongs to another QEMU machine')
    reply = dict(backend='qemu-dos', run=run, op=op, stream_generation=result['stream_generation'],
                 completed_source_raster=result['completed_source_raster'])
    if op == 'advance':
        native = result['native_result']
        reply.update(advance_completed=result['advance_completed'], outcome=result['outcome'],
                     stop=native.get('stop'), breakpoints=native.get('breakpoints', []))
        frame = result.get('frame') or {}
        reply.update(frame_id=frame.get('frame-id'), width=frame.get('width'), height=frame.get('height'))
    else:
        for name in ('state', 'frame_id', 'width', 'height'):
            reply[name] = result[name]
        reply['reason'] = result['native'].get('reason')
    return reply


def check_click(x, y, cell_grid, *, button, hold_ms, placement, delivery=None, timeout_ms=3000):
    if placement != 'center':
        raise ValueError('QEMU INT 33h uses center placement on the 320x200 source raster')
    px, py, cell = cell_center(cell_grid, x, y, dict(width=320, height=200))
    validate_coordinate_click(px, py, delivery=delivery, button=button, hold_ms=hold_ms,
                              timeout_ms=timeout_ms, capture=True)
    return px, py, cell


def _report(ctx, target, result, machine):
    # Retain only the evidence needed for an explicit next action. In
    # particular, never hand an input lease out to a portable recipe.
    for key in ('outcome', 'complete', 'effect', 'next_action', 'stage', 'frame_phase',
                'mode_id', 'frame_id', 'target'):
        if key in result:
            target[key] = result[key]
    frame = result.get('frame')
    if frame:
        target['frame'] = {k: frame[k] for k in ('artifact', 'name', 'sha256')}
        target['frame'].update({k: frame['metadata'][k] for k in ('width', 'height', 'mode_id', 'frame_id')})
    landing = result.get('target_landing')
    target['position'] = landing['position'] if landing else None
    click = result.get('click') or {}
    target['click'] = {k: click[k] for k in ('stage', 'outcome', 'verified_hold_ns') if k in click}
    target['click']['guest_consumed'] = None
    if click.get('observation_refusal'):
        target['click']['refusal'] = click['observation_refusal']['code']
    for name in ('motion', 'press', 'hold', 'release'):
        phase = result.get(name) if name == 'motion' else click.get(name)
        if not phase:
            continue
        execution = phase.get('execution') or {}
        reason = (execution.get('session') or {}).get('stop_reason') or {}
        target['click'][name] = dict(outcome=execution.get('outcome'), stop=execution.get('stop'),
                                    breakpoints=reason.get('breakpoint_ids'),
                                    observed_edge_at_target=phase.get('observed_edge_at_target'))
    if (ctx.d.vm is not machine or ctx.d.run_id != target['run']
            or result.get('run', target['run']) != target['run']):
        target['owner_changed'] = True
        return
    if result.get('next_action') == 'release_owned_button' and click.get('lease'):
        ctx._qemu_button = (machine, target['run'], target['button'], click['lease'])


def _complete(target, result):
    frame = (result.get('frame') or {}).get('metadata') or {}
    source = result.get('source') or {}
    detail = result.get('click') or {}
    hold = detail.get('verified_hold_ns')
    identity = ('frame_id', 'mode_id', 'session_id')
    return (result.get('complete') is True and result.get('outcome') == 'completed'
            and result.get('effect') == 'press_and_release_observed' and result.get('next_action') is None
            and result.get('frame_phase') == 'before_observed_input'
            and result.get('delivery') == target['delivery']
            and result.get('x') == target['x'] and result.get('y') == target['y']
            and target['position'] == result.get('target') == [2 * target['x'], target['y']]
            and all(frame.get(key) is not None and frame[key] == source.get(key) for key in identity)
            and frame['frame_id'] == result.get('frame_id') and frame['mode_id'] == result.get('mode_id')
            and detail.get('button') == target['button']
            and type(hold) is int and hold >= target['hold_ms'] * 1_000_000
            and all((detail.get(key) or {}).get('observed_edge_at_target') is True
                    for key in ('press', 'release')))


def click(ctx, x, y, cell_grid, *, button, hold_ms, placement, delivery=None, timeout_ms=3000):
    from .z_controller import SessionClickError

    px, py, cell = check_click(x, y, cell_grid, button=button, hold_ms=hold_ms,
                               placement=placement, delivery=delivery, timeout_ms=timeout_ms)
    session = ctx.d
    if not available(session):
        raise ValueError('QEMU coordinate input needs the precise retrace profile and the selected driver')
    vm = session.vm
    target = dict(backend='qemu-dos', run=session.run_id, x=px, y=py, cell=cell,
                  placement=placement, delivery=delivery, button=button, hold_ms=hold_ms)
    try:
        result = session.click_frame(px, py, name=f'z-click-{time.monotonic_ns()}.png',
                                     delivery=delivery, button=button, hold_ms=hold_ms, timeout_ms=timeout_ms)
    except Exception as error:
        detail = getattr(error, 'coordinate_click', None)
        if detail is not None:
            _report(ctx, target, detail, vm)
        raise SessionClickError(target, error) from error
    _report(ctx, target, result, vm)
    if target.get('owner_changed') or not _complete(target, result):
        raise SessionClickError(target, 'Inspect the observed phases and outstanding inputs before continuing')
    return target


def release_button(ctx, button):
    """Queue the single outstanding release from this controller's interrupted click."""
    session = ctx.d
    retained = getattr(ctx, '_qemu_button', None)
    if (retained is None or retained[0] is not session.vm or retained[1] != session.run_id
            or button != retained[2]):
        raise ValueError('No matching interrupted click on this QEMU machine')
    machine, run, _, lease = retained
    if not machine.lock.acquire(timeout=5):
        raise TimeoutError('QEMU machine is busy')
    try:
        state = session.input_state()
        item = state['leases'].get(lease)
        if (session.vm is not machine or session.run_id != run or not state['valid']
                or state['pending_edges'] or len(state['leases']) != 1 or not item
                or item['device'] != 'mouse' or item['button'] != button
                or item['release'] is not None or item['make'] != 'qmp_accepted'):
            raise ValueError('The interrupted mouse hold is no longer exclusive to this controller')
        result = session.mouse_button_up(lease)
        ctx._qemu_button = None
        if (session.vm is not machine or result['run'] != run or result['lease'] != lease
                or result['session_id'] != state['session_id'] or result['release'] != 'python_pending'):
            raise ValueError('Could not confirm the button release request. Inspect existing input first')
        return dict(backend='qemu-dos', run=run, button=button, releases_queued=1, guest_consumed=None)
    finally:
        machine.lock.release()
