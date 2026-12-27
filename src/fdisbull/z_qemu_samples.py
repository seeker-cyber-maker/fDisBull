"""Sample one stopped real-mode DOS program at verified virtual intervals."""
import base64
import hashlib
import re
import time

from .debug_errors import DebuggerError
from .operation_budget import deadline_scope, request_deadline
from .qemu_execution_rpc import _bound, _owner, control_lifetime, return_reason
from .z_dos import check_sample_options, read_linear


def available(session):
    caps = session.capabilities
    return (caps.get('dos_run_guest_ms') is True and caps.get('source_trace_clock') is True
            and caps.get('dos_process_observation') is True
            and not (getattr(session, '_process', None) or {}).get('v86_context'))


def _neutral(session):
    from .qemu_scene_act import _clear_input
    try:
        _clear_input(session, session.vm, initialize=False)
    except ValueError:
        return False
    return not session._input_schedule_bound()


def _stop(session, run):
    reason = run['session']['stop_reason']
    stop = dict(kind=reason['kind'], trigger=run['outcome'], hook_count=len(run.get('hook_hits', [])))
    if run['outcome'] in ('breakpoint', 'watchpoint'):
        from .qemu_step_rpc import stop_reason
        stop.update(stop_reason(session, run))
    elif run['outcome'] in ('guest_exit', 'guest_tsr'):
        stop.update(return_reason(run['process']['termination']))
    elif reason.get('address') is not None:
        stop['address'] = dict(space='linear', offset=reason['address'])
    return stop


def _unverified_stop(native):
    # Cleanup can fail after GDB stopped. Keep only a diagnostic, never a
    # continuation decision or an unbounded copy of the native event.
    state = native.get('session') if type(native) is dict else None
    reason = state.get('stop_reason') if type(state) is dict else None
    if type(reason) is not dict or type(reason.get('kind')) is not str:
        return None
    info = dict(kind=reason['kind'][:40])
    address = reason.get('address')
    if type(address) is str and re.fullmatch('0x[0-9a-fA-F]{1,16}', address):
        info['address'] = address
    return info


class _Samples:
    def __init__(self, session, probes, guest_ms, timeout_ms, linear_bytes):
        self.session, self.vm = session, session.vm
        self.started = time.monotonic()
        self.deadline = min(request_deadline(session, timeout_ms), _bound(session, self.vm))
        self.owner, self.lifetime = _owner(session), control_lifetime(session)
        self.sid, self.size = session.session_id, linear_bytes
        self.phase, self.index = 'admission', 0
        self.result = dict(format='fdisbull-execution-context-samples-1', backend='qemu-dos',
            run=session.run_id, status='sampled', clock='QEMU_CLOCK_VIRTUAL', fast_forward=False,
            requested_probes=probes, completed_probes=0, guest_ms_per_probe=guest_ms,
            observations=[], selector_candidates=[], errors=[],
            scope='Stopped real-mode registers and measured virtual time. No instruction or selector inference.')

    def remaining(self):
        s = self.session
        if (s.vm is not self.vm or _owner(s) != self.owner or control_lifetime(s) != self.lifetime
                or s.closed or self.vm.process.poll() is not None):
            raise DebuggerError('QEMU sample owner changed')
        ms = int((min(self.deadline, _bound(s, self.vm)) - time.monotonic()) * 1000)
        if ms <= 0:
            raise TimeoutError('QEMU sample deadline expired')
        return ms

    def call(self, method):
        self.remaining()
        row = self.session.call(method, {'session_id': self.sid})
        self.remaining()
        if (row['session_id'] != self.sid
                or row['state_revision'] != self.vm.session_revision.snapshot()['state_revision']):
            raise DebuggerError('Foreign or stale QEMU sampling reply')
        return row

    def interval(self, run):
        """Only a confirmed timer alone may authorize another continuation."""
        from .qemu_clock import clock_timer_stop_is_ordinary
        ms, budget = self.result['guest_ms_per_probe'], run['clock_budget']
        if (run['run'] != self.result['run'] or run['backend'] != 'qemu-dos'
                or run['fast_forward'] is not False or run['requested_guest_ms'] != ms
                or run['clock_domain'] != self.result['clock'] or budget['clock_domain'] != run['clock_domain']
                or budget['requested_delta_ns'] != ms * 1_000_000
                or budget['deadline_ns'] != budget['start_ns'] + ms * 1_000_000
                or budget['elapsed_ns'] != run['guest_elapsed_ns']
                or run['guest_elapsed_ms'] != budget['elapsed_ns'] / 1_000_000
                or run['deadline_reached'] is not budget['deadline_reached']):
            raise DebuggerError('QEMU sampling interval conflicts with its request or clock receipt')
        if run['outcome'] != 'guest_time':
            return
        if (not clock_timer_stop_is_ordinary(dict(run, outcome=run['native_outcome']))
                or budget['elapsed_ns'] < ms * 1_000_000 or run.get('breakpoints')
                or run.get('input_delivery') or run.get('hook_hits') or run.get('layer_conflict')
                or run.get('save_boundary_conflict')):
            raise DebuggerError('QEMU sample timer does not identify an ordinary stop')

    def observe(self, stop, run=None):
        self.phase = 'registers'
        regs = self.call('state.get_registers')
        raw = regs['native_result']
        if regs['cpu_mode'] != 'real' or (run is not None and raw != run['registers']):
            raise ValueError('QEMU sample differs from the stopped real-mode bank')
        pc = raw['linear_pc']
        timing = self.call('execution.timing')
        ns = timing['virtual_ns']
        if (timing['guest_ticks_source'] != self.result['clock']
                or timing['state_revision'] != regs['state_revision']):
            raise ValueError('QEMU register and clock revisions differ')
        row = dict(index=self.index, phase='after_normal_run' if run else 'initial', cpu_mode='real',
                   cs=regs['segments']['cs'], ip=regs['instruction_pointer'], flags=regs['flags'],
                   esp=regs['general']['esp'], guest_ns=ns, clock_epoch=timing['clock_epoch'],
                   state_revision=timing['state_revision'], stop=stop)
        if run:
            budget = run['clock_budget']
            previous = self.result['observations'][-1]
            if (budget['epoch'] != timing['clock_epoch'] or timing['clock_epoch'] != previous['clock_epoch']
                    or budget['start_ns'] != previous['guest_ns'] or ns != budget['stopped_ns']
                    or ns - previous['guest_ns'] != run['guest_elapsed_ns']):
                raise ValueError('QEMU interval changed clock or stopped time')
            row.update(requested_guest_ms=run['requested_guest_ms'], observed_guest_ms=run['guest_elapsed_ms'],
                       observed_guest_ns=run['guest_elapsed_ns'])
        elif stop['kind'] == 'startup':
            address = stop['address']
            if address['segment'] != row['cs'] or address['offset'] != row['ip']:
                raise ValueError('QEMU startup identity no longer matches the CPU')
        elif stop['kind'] in ('guest_time', 'step'):
            if stop['address'] != dict(space='linear', offset=pc):
                raise ValueError('QEMU last stop differs from the current PC')
            if stop['kind'] == 'guest_time' and (stop['clock_epoch'], stop['virtual_ns']) != (timing['clock_epoch'], ns):
                raise ValueError('QEMU last timer no longer matches the stopped clock')
        self.result['observations'].append(row)
        if self.size:
            self.phase = 'linear_ip_probe'
            numeric = int(row['ip'], 16)
            probe = row['linear_ip_probe'] = dict(requested_bytes=self.size, address=hex(numeric),
                mapping='unqualified numeric IP as a linear address, without CS translation')
            self.remaining()
            try:
                value = read_linear(self.session, numeric, self.size)
            except DebuggerError:
                raise
            except ValueError as error:
                probe.update(status='unresolved', reason=str(error)[:160])
            else:
                data = base64.b64decode(value['data_base64'], validate=True)
                if (value['session_id'] != self.sid or value['state_revision'] != row['state_revision']
                        or value['capture_epoch'] != self.lifetime[2]
                        or value['address'] != dict(space='linear', offset=f'0x{numeric:08X}')
                        or value['byte_count'] != self.size or len(data) != self.size
                        or value['sha256'] != hashlib.sha256(data).hexdigest()):
                    raise DebuggerError('Inconsistent stopped byte probe')
                probe.update(status='observed_bytes', hex=data.hex())
        self.remaining()
        if self.vm.session_revision.snapshot()['state_revision'] != row['state_revision']:
            raise DebuggerError('Stopped observation crossed a QEMU session revision')

    def collect(self):
        s, result = self.session, self.result
        self.phase = 'initial_status'
        status = self.call('session.status')
        stop = result['initial_stop'] = status.get('last_stop') or dict(kind='unknown')
        if status['state'] != 'stopped' or status['process']['state'] != 'active':
            result.update(status='not_stopped', stop=stop)
            return
        if stop['kind'] not in ('startup', 'step', 'guest_time'):
            result.update(status='stopped', stop=stop)
        if not _neutral(s):
            if result['status'] == 'sampled':
                result['status'] = 'input_pending'
            return
        self.observe(stop)
        if result['status'] != 'sampled':
            return
        for self.index in range(1, result['requested_probes'] + 1):
            self.phase = 'run'
            if not _neutral(s):
                result['status'] = 'input_pending'
                return
            run = s.run(guest_ms=result['guest_ms_per_probe'], timeout_ms=self.remaining(), stop_on_hook=True)
            self.interval(run)
            result['completed_probes'] += 1
            stop = _stop(s, run)
            if run['outcome'] != 'guest_time':
                result.update(status='stopped', stop=stop)
                if run['outcome'] not in ('breakpoint', 'watchpoint') or stop['hook_count']:
                    return
            self.observe(stop, run)
            if result['status'] != 'sampled':
                return


def sample_contexts(session, probes=12, guest_ms=1, timeout_ms=5000, *, linear_bytes=0):
    check_sample_options(probes, guest_ms, timeout_ms, linear_bytes=linear_bytes)
    if not available(session):
        raise ValueError('Sampling needs a real-mode QEMU DOS process with a virtual timer')
    samples = _Samples(session, probes, guest_ms, timeout_ms, linear_bytes)
    result, lock = samples.result, samples.vm.lock
    try:
        if not lock.acquire(timeout=min(10, samples.remaining() / 1000)):
            raise TimeoutError('QEMU sample owner is busy')
        try:
            with deadline_scope(session, samples.deadline, admission_ms=1):
                samples.collect()
        finally:
            lock.release()
    except Exception as error:
        if result['status'] != 'stopped':
            result['status'] = 'deadline' if isinstance(error, TimeoutError) else 'error'
        diagnostic = _unverified_stop(getattr(error, 'result', None))
        if diagnostic:
            result['unverified_stop'] = diagnostic
        result['errors'].append(dict(probe=samples.index, phase=samples.phase, reason=type(error).__name__))
    result['elapsed_ms'] = round((time.monotonic() - samples.started) * 1000, 3)
    return result
