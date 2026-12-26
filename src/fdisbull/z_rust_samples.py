"""Observe a paused DOS demo using the owner's guest timer and journal."""

import re
import time

from .operation_budget import request_deadline, rpc_budget
from .rust_dos_deterministic import require_same_draw_stop
from .rust_dos_native_fetch import _same
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError


def check_options(probes=12, guest_ms=1, timeout_ms=5000, *, linear_bytes=0):
    """Check a direct or saved request before any step can run."""
    if type(linear_bytes) is not int or not 0 <= linear_bytes <= 64:
        raise ValueError('linear_bytes must be 0..64')
    for label, value, limit in (('probes', probes, 64), ('guest_ms', guest_ms, 100),
                                ('timeout_ms', timeout_ms, 60000)):
        if type(value) is not int or not 1 <= value <= limit:
            raise ValueError(f'{label} must be 1..{limit}')


def can_sample(session):
    """The controller can list this verb without contacting the emulator."""
    clock = getattr(session, 'deterministic', None)
    feature = getattr(session, '_native_feature', None)
    return (getattr(session, 'backend_name', None) == 'rust-dos'
            and (clock is True or (clock is False and callable(feature)
                                   and feature('ordinary_sample_v1') is True)))


def _ordinary_pause(probe, status):
    return (status.get('deterministic', False) is None and status.get('paused') is True
            and probe.native_instance and status.get('instance') == probe.native_instance
            and status.get('op') is None and status.get('quiescent') is True
            and type(status.get('input_queue')) is int and status['input_queue'] == 0)


def _ordinary_stop(probe, prior, expected, ack, op, deadline):
    """Wait on the original operation only. Never follow a superseding resume."""
    first = ack.get('seq')
    if (ack.get('ok') is not True or ack.get('paused') is not False
            or type(op) is not int or op <= 0 or not _same(ack.get('req'), op)
            or type(first) is not int or first <= prior['state_seq']
            or not _same(ack.get('state_seq'), first) or op == prior['stop'].get('op')
            or not _same(ack.get('sample'), expected)):
        raise RustDOSProbeError('Unconfirmed ordinary sample acknowledgement')
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError('Sample deadline after dispatch')
    report = probe._json_request('GET', f'/api/ops/{op}?wait={int(left * 1000)}', timeout=left)
    if report.get('state') == 'pending':
        raise TimeoutError('Sample deadline waiting for a stop')
    stop = report.get('stop')
    if (not _same(report.get('op'), op) or report.get('kind') != 'resume'
            or report.get('state') != 'stopped' or report.get('superseded_by') is not None
            or report.get('error') is not None or not _same(report.get('start_seq'), first)
            or not isinstance(stop, dict) or not _same(report.get('end'), stop)
            or stop.get('type') != 'paused' or type(stop.get('seq')) is not int or stop['seq'] <= first
            or not _same(report.get('end_seq'), stop['seq']) or not _same(stop.get('op'), op)
            or not _same(stop.get('sample'), expected)):
        raise RustDOSProbeError('Ordinary sample operation did not own the reported stop')
    current = probe.status(timeout=2.0)
    if (not _ordinary_pause(probe, current) or current['instance'] != prior['instance']
            or not _same(current.get('stop'), stop) or not _same(current.get('stop_seq'), stop['seq'])
            or not _same(current.get('state_seq'), stop['seq'])
            or not _same(current.get('activity', {}).get('emulated_ns'), stop.get('emu_ns'))
            or not _same(current.get('icount'), stop.get('icount'))
            or type(stop.get('icount')) is not int or stop['icount'] < prior['icount']
            or type(stop.get('emu_ns')) is not int or stop['emu_ns'] < expected['start_ns']):
        raise RustDOSProbeError('Ordinary sample changed before readback')
    if stop.get('reason') == 'sample_time':
        if (not _same(stop.get('cause'), op) or stop.get('by') is not None
                or current.get('program') != prior['program'] or stop['emu_ns'] < expected['target_ns']):
            raise RustDOSProbeError('Unconfirmed ordinary sample time')
    return current


def _recover_sample(session, op, error):
    # A manual pause can belong to someone else. Leave it in place. Never
    # send an unguarded pause to a successor or retry an uncertain resume.
    probe = session.probe
    try:
        with probe.request_budget(None):
            state = probe.status(timeout=2.0)
            if state.get('paused') is True:
                return
            # A lost acknowledgement leaves the owner unproven. The
            # current ID is only a candidate for a read-only wait.
            active = state.get('op')
            if type(op) is int and op > 0 and not _same(active, op):
                error.add_note('The current operation is no longer this sample')
                return
            if type(active) is int and active > 0:
                try:
                    probe._json_request('GET', f'/api/ops/{active}?wait=1000', timeout=2.0)
                except (RustDOSProbeError, TimeoutError) as wait_error:
                    error.add_note(str(wait_error))
            state = probe.status(timeout=2.0)
            if state.get('paused') is True:
                return
            if not _same(state.get('op'), active):
                error.add_note('Another operation replaced the sample')
                return
            raise RustDOSProbeError('Could not confirm suspension after an ordinary sample')
    except Exception as failure:
        error.add_note(str(failure))
        session._close_after_error(error)


def _ordinary_interval(session, prior, guest_ms, deadline):
    probe = session.probe
    fresh = probe.status(timeout=2.0)
    require_same_draw_stop(prior, fresh, 'ordinary context sampling')
    if not _ordinary_pause(probe, fresh) or not can_sample(session) or session.deterministic is not False:
        raise RustDOSProbeError('Ordinary sampling needs a negotiated, idle pause')
    _ensure_idle(session)
    before = fresh['activity']['emulated_ns']
    target = before + guest_ms * 1_000_000
    expected = dict(guest_ms=guest_ms, start_ns=before, target_ns=target)
    started = time.monotonic()
    if started >= deadline:
        raise TimeoutError('Sample deadline before dispatch')
    op = None
    try:
        ack = probe.native_control('sample_context', dict(guest_ms=guest_ms, instance=prior['instance']),
                                   if_state_seq=prior['state_seq'], timeout=min(2.0, deadline - started))
        op = ack.get('op')
        current = _ordinary_stop(probe, prior, expected, ack, op, deadline)
    except RustDOSEditConflict:
        raise
    except BaseException as error:
        _recover_sample(session, op, error)
        raise
    reason = current['stop']['reason']
    after = current['activity']['emulated_ns']
    outcome = 'guest_time' if reason == 'sample_time' else session._stop_outcome(current, reason)
    reply = dict(run=session.run_id, backend='rust-dos', op=op, outcome=outcome, state='paused',
                 timed_out=False, deterministic=False, guest_ms=guest_ms, requested_guest_ms=guest_ms,
                 guest_start_ns=before, guest_stop_ns=after, guest_target_ns=target,
                 guest_elapsed_ms=(after - before) / 1_000_000, guest_boundary_delta_ns=after - target,
                 host_elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                 fast_forward_requested=False, fast_forward_effective=False, status=current, hook_hits=[])
    session._describe_run_stop(reply)
    session._execution_event('run', reply)
    return reply


def _ensure_idle(session):
    # Neither owner timer can bypass a client-owned operation.
    busy = ('_hooks', '_access_points', '_watch_ranges', '_layers', '_overlay',
            '_keyboard_leases', '_mouse_leases', '_tap_owners', '_frame_input_ops',
            '_spatial_guard_active', '_spatial_guard_failed')
    if (any(getattr(session, key, None) for key in busy)
            or (getattr(session, '_cpu_delta_history', None) or {}).get('frozen')):
        raise ValueError('Finish active observations and input before sampling Rust-DOS')


def _compact(status, reply=None):
    stop = status.get('stop') or {}
    summary = dict(kind=stop.get('reason'), trigger=stop.get('reason'), hook_count=0)
    if reply is not None:
        summary.update(trigger=(reply.get('stop') or {}).get('trigger', reply.get('outcome')),
                       hook_count=len(reply.get('hook_hits') or []))
    for name in ('seq', 'op', 'breakpoint_id'):
        if name in stop:
            summary[name] = stop[name]
    if stop.get('reason') == 'breakpoint' and 'breakpoint' in stop:
        summary['breakpoint_id'] = stop['breakpoint']
    if status.get('client_wait_timed_out') is True:
        summary['client_wait_timed_out'] = True
    return summary


def _observe(status, index, reply=None, *, ordinary=False):
    """Use the registers attached to the pause. Never sample a later resume."""
    require_same_draw_stop(status, status, 'context sampling')
    stop = status['stop']
    ns = status['activity']['emulated_ns']
    clock = status.get('deterministic', False)
    valid_clock = (clock is None) if ordinary else (isinstance(clock, dict) and bool(clock))
    if (not isinstance(status.get('instance'), str) or not status['instance']
            or not valid_clock
            or type(stop.get('seq')) is not int or not 0 < stop['seq'] == status['stop_seq'] == status['state_seq']
            or type(stop.get('emu_ns')) is not int or stop['emu_ns'] != ns
            or type(stop.get('icount')) is not int or stop['icount'] != status['icount']
            or stop.get('cs_ip') != status['cs_ip'] or stop.get('type') != 'paused'
            or not isinstance(stop.get('reason'), str) or not stop['reason']):
        raise ValueError('Missing or inconsistent Rust-DOS pause')
    regs = stop['registers']
    mode = status['cpu_mode']
    if mode not in ('real', 'v86', 'protected') or regs['system']['mode'] != mode:
        raise ValueError('Inconsistent Rust-DOS CPU mode')
    if stop['reason'] == 'program_start':
        program = stop['program']
        if (type(stop.get('op')) is not int or stop['op'] <= 0
                or program.get('name') != status['program'] or program.get('entry') != status['cs_ip']):
            raise ValueError('The current pause does not identify this program entry')
    ip = regs['eip'] if mode == 'protected' else regs['ip']
    for value, width in ((regs['cs'], 4), (ip, 8 if mode == 'protected' else 4),
                         (regs['eflags'], 8), (regs['esp'], 8)):
        if not isinstance(value, str) or not re.fullmatch(r'[a-fA-F0-9]{%d}' % width, value):
            raise ValueError('Invalid paused register')
    positions = {(regs['cs'] + ':' + ip).upper()}
    if mode == 'protected' and int(ip, 16) <= 0xffff:
        positions.add((regs['cs'] + ':' + ip[-4:]).upper())
    if status['cs_ip'].upper() not in positions:
        raise ValueError('Journal registers disagree with the stop position')
    row = dict(index=index, phase='initial' if index == 0 else 'after_normal_run',
               cpu_mode=mode, cs=regs['cs'], ip=ip, flags=regs['eflags'], esp=regs['esp'],
               guest_ns=ns, state_seq=status['state_seq'], stop_seq=status['stop_seq'],
               icount=status['icount'], stop=_compact(status, reply))
    if ordinary and reply is not None:
        row['guest_target_ns'] = reply['guest_target_ns']
    if reply is not None:
        row.update(requested_guest_ms=reply.get('requested_guest_ms'),
                   observed_guest_ms=reply.get('guest_elapsed_ms'))
    return row


def _budget_stop(session, prior, reply, guest_ms):
    """Only the owner's confirmed time stop can authorize the next slice."""
    status, stop = reply['status'], reply.get('stop') or {}
    native = status['stop']
    start = prior['activity']['emulated_ns']
    end = status['activity']['emulated_ns']
    target = start // 1_000_000 + guest_ms
    return (reply.get('run') == session.run_id and reply.get('backend') == 'rust-dos'
            and reply.get('state') == 'paused' and reply.get('deterministic') is True
            and reply.get('outcome') == stop.get('trigger') == 'guest_time'
            and stop.get('source') == 'owner' and stop.get('native_kind') == native.get('reason') == 'time'
            and reply.get('timed_out') is False and reply.get('hook_hits') == []
            and reply.get('fast_forward_requested') is False and reply.get('fast_forward_effective') is False
            and type(reply.get('op')) is int and type(native.get('op')) is int
            and reply['op'] == native['op'] > 0 and native['op'] != prior['stop'].get('op')
            and type(reply.get('requested_guest_ms')) is int and reply['requested_guest_ms'] == guest_ms
            and type(reply.get('until_ms')) is int and reply['until_ms'] == target
            and type(reply.get('guest_start_ns')) is int and reply['guest_start_ns'] == start
            and type(reply.get('guest_stop_ns')) is int and reply['guest_stop_ns'] == end
            and end >= target * 1_000_000 and end > start
            and type(reply.get('guest_elapsed_ms')) in (float, int)
            and reply['guest_elapsed_ms'] == (end - start) / 1_000_000
            and status['instance'] == prior['instance'] and status['program'] == prior['program']
            and status.get('op') is None and status.get('quiescent') is True
            and status['input_queue'] == 0
            and status['state_seq'] > prior['state_seq'] and status['stop_seq'] > prior['stop_seq']
            and status['icount'] >= prior['icount'])


def _live(session):
    current = session.status()
    if (current.get('live') is not True or current.get('backend') != 'rust-dos'
            or not session.run_id or current.get('run') != session.run_id):
        raise ValueError('Rust-DOS sampling needs a live owner')
    return current


def _linear_ip_probe(session, status, row, size):
    """Test the numeric IP as a linear address without adding a segment base."""
    from .rust_dos_ram import paused_linear_reader

    address = int(row['ip'], 16)
    probe = dict(mapping='unqualified numeric-IP-as-linear hypothesis; selector translation unknown',
                 requested_bytes=size, address=hex(address))
    row['linear_ip_probe'] = probe
    try:
        _ensure_idle(session)
        with paused_linear_reader(session, expected=status) as read:
            try:
                data = read(address, size)
            except ValueError as error:
                # Missing RAM is a local qualification result. Leave the
                # context normally so the final pause check still runs.
                if type(error) is not ValueError:
                    raise
                probe.update(status='unresolved', reason='ValueError: ' + str(error)[:240])
                return
    except Exception as error:
        probe.update(status='unresolved', reason=type(error).__name__ + ': ' + str(error)[:240])
        raise
    # The reader's final owner and CPU checks have now succeeded.
    probe.update(status='observed_bytes', hex=data.hex())


def sample_contexts(session, probes=12, guest_ms=1, timeout_ms=5000, *, linear_bytes=0):
    """Sample from entry and preserve other pauses.

    With linear_bytes=1..64, inspect qualified RAM at each numeric IP.
    No CS base is added and the result never identifies executed code.
    """
    check_options(probes, guest_ms, timeout_ms, linear_bytes=linear_bytes)
    if not can_sample(session):
        raise ValueError('Sample Rust-DOS contexts with --deterministic or negotiated ordinary_sample_v1')
    return _sample(session, probes, guest_ms, timeout_ms, linear_bytes)


@rpc_budget
def _sample(session, probes, guest_ms, timeout_ms, linear_bytes):
    start = time.monotonic()
    deadline = request_deadline(session, timeout_ms)
    outer = session.probe._request_deadline
    if outer is not None:
        deadline = min(deadline, outer)
    with session.probe.request_budget(deadline):
        return _collect(session, probes, guest_ms, start, deadline, linear_bytes)


def _collect(session, probes, guest_ms, start, deadline, linear_bytes):
    result = dict(format='fdisbull-execution-context-samples-1', backend='rust-dos', status='sampled',
                  requested_probes=probes, completed_probes=0, guest_ms_per_probe=guest_ms,
                  fast_forward=False, observations=[], selector_candidates=[], errors=[],
                  scope='Paused register snapshots from this run. No address translation or memory probes.')
    if linear_bytes:
        result['scope'] = ('Paused registers and optional bytes at the numeric IP as an unqualified '
                           'linear address. These bytes do not establish selector mapping or executed instructions.')
    probe, run = session.probe, session.run_id

    def check_owner():
        if session.probe is not probe or session.run_id != run:
            raise RustDOSProbeError('Context sampling changed Rust-DOS session')

    ordinary = session.deterministic is False
    if ordinary:
        result['clock'] = 'ordinary'
    confirmed = None
    phase, index = 'initial_status', 0
    try:
        if time.monotonic() >= deadline:
            result['status'] = 'deadline'
            return result
        status = _live(session)
        if status['run'] != run:
            raise RustDOSProbeError('Context sampling received a different run')
        result['run'] = run
        result['initial_stop'] = _compact(status)
        if status.get('paused') is not True or status.get('state') != 'paused':
            result.update(status='not_stopped', stop=result['initial_stop'])
            return result
        phase = 'registers'
        if ordinary and (not session.probe.native_instance or status.get('instance') != session.probe.native_instance):
            raise ValueError('Ordinary sampling needs this negotiated instance')
        result['observations'].append(_observe(status, 0, ordinary=ordinary))
        if status['stop']['reason'] != 'program_start':
            result.update(status='stopped', stop=result['initial_stop'])
        if linear_bytes:
            phase = 'linear_ip_probe'
            check_owner()
            _linear_ip_probe(session, status, result['observations'][0], linear_bytes)
        if result['status'] == 'stopped':
            return result
        for index in range(1, probes + 1):
            phase = 'admission'
            check_owner()
            _ensure_idle(session)
            if (status.get('quiescent') is not True or status.get('op') is not None
                    or status.get('input_queue') != 0):
                result.update(status='stopped', stop=_compact(status))
                break
            left = int((deadline - time.monotonic()) * 1000)
            if left <= 0:
                result['status'] = 'deadline'
                break
            phase = 'run'
            prior = status
            if ordinary:
                reply = _ordinary_interval(session, prior, guest_ms, deadline)
            else:
                reply = session._run_deterministic(guest_ms=guest_ms, timeout_ms=left,
                                                   fast_forward=False, expected_stop=prior)
            result['completed_probes'] += 1
            status = reply['status']
            result['stop'] = _compact(status, reply)
            timer = 'sample_time' if ordinary else 'time'
            terminal = (reply.get('outcome') != 'guest_time' or status.get('stop', {}).get('reason') != timer
                        or reply.get('hook_hits') or reply.get('timed_out')
                        or status.get('client_wait_timed_out') is True)
            if terminal:
                result['status'] = 'stopped'
            if reply.get('outcome') in ('guest_exit', 'guest_tsr'):
                break
            phase = 'registers'
            if linear_bytes:
                check_owner()
                if status.get('instance') != prior['instance'] or status.get('program') != prior['program']:
                    raise RustDOSProbeError('Guest changed during context sampling')
            row = _observe(status, index, reply, ordinary=ordinary)
            if not ordinary and not terminal and not _budget_stop(session, prior, reply, guest_ms):
                raise ValueError('Unconfirmed Rust-DOS timer stop')
            result['observations'].append(row)
            if linear_bytes:
                phase = 'linear_ip_probe'
                check_owner()
                _linear_ip_probe(session, status, row, linear_bytes)
            if terminal:
                break
        else:
            phase = 'confirmation'
            if time.monotonic() >= deadline:
                result['status'] = 'deadline'
            else:
                check_owner()
                confirmed = _live(session)
                check_owner()
                require_same_draw_stop(status, confirmed, 'final context sample')
                if ordinary and not _ordinary_pause(session.probe, confirmed):
                    raise RustDOSProbeError('Ordinary sample lost its final pause')
    except Exception as error:
        if result['status'] != 'stopped':
            transport_expired = isinstance(error, TimeoutError) and (ordinary or phase == 'linear_ip_probe')
            expired = time.monotonic() >= deadline or transport_expired
            result['status'] = 'deadline' if expired else 'error'
        result['errors'].append(dict(phase=phase, probe=index, reason=type(error).__name__ + ': ' + str(error)[:240]))
    finally:
        if not result['errors']:
            from .z_dos import _observed_selectors
            result['selector_candidates'] = _observed_selectors(result['observations'])
        result['elapsed_ms'] = round((time.monotonic() - start) * 1000, 3)
        if result['status'] == 'sampled' and time.monotonic() >= deadline:
            result['status'] = 'deadline'
    # Only the final, fully verified operation can hand off its pause.
    # Reading a sample left by a different caller never reaches this path.
    if (ordinary and result['status'] == 'sampled' and confirmed is not None
            and confirmed['cpu_mode'] == 'protected'):
        from .z_rust_near import _retain_stop, supports_sample_continuation
        if supports_sample_continuation(session):
            _retain_stop(session, confirmed)
    return result
