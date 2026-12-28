"""One retained Project/DebugSession with reloadable, trusted Python Z actions.

The explicitly selected action file is arbitrary trusted Python, not a sandbox.
It exports ACTIONS = {'look': {'handler': look, 'description': 'Observe',
'entry': 'known scene', 'next_state': 'same scene'}}. Handlers take (ctx, **params).
Metadata describes the contract; handlers must check their actual entry state.
Keep target mutable state in ctx.state; the project/session also survive reloads,
while action-module globals do not. Compose with ctx.invoke('verb', **params).

JSON-lines requests use {"id": ..., "verb": ..., "params": {...}}. Reserved verbs
are list, call, run, frame and close. Raw call deliberately returns the complete
backend reply; action authors can consume it and return compact witnesses. Target
Python may have arbitrary side effects or block: its execution is not preempted,
and failed actions are never automatically rolled back or retried.
"""

from contextlib import contextmanager, redirect_stdout
from collections import Counter
import base64
import inspect
import json
import math
import re
from pathlib import Path
import sys
import threading
import time
from types import ModuleType
import uuid

from .z_rust_requests import NEAR as _NEAR_CALLS
from .z_vga import LOGICAL_SIZES


_SESSION_VERBS = {
    'session-status': 'Read the owned debugger state and the names of this controller’s checkpoints',
    'session-keyboard': 'Inspect pending keyboard input and key ownership without advancing the guest',
    'session-press': 'Submit one physical key or chord at default timing. Run separately and verify the result',
    'session-click': 'Click a cell on a paused frame with center or dosbox placement. Run separately and check the guest',
    'session-save': 'Save a guest checkpoint under a name local to this controller',
    'session-restore': 'Reload a checkpoint from this controller. Host files and authored state stay unchanged',
}

_FRAME_COMPARISONS = ('native', *(f'{mode}-rgb{bits}' for mode in LOGICAL_SIZES for bits in (6, 8)))

BUILTINS = {
    **_SESSION_VERBS,
    'list': 'List freshly loaded action contracts',
    'call': 'Explicit raw backend call through the owned session',
    'run': 'Run with an explicit guest-time budget and host deadline',
    'frame': 'Capture a retained frame; optionally export it',
    'expect-frame': 'Check a stored rectangle and stop on mismatch. Comparisons include ' + ', '.join(_FRAME_COMPARISONS)
                    + '. Only text80-rgb6 accepts an optional cursor_band [column,row,first_scanline,last_scanline].',
    'serializer-candidates': 'Extract bounded candidate state bindings from identified x86-32 serializer callers',
    'serializer-discovery': 'Find loaded filename anchors, caller ranges and register ABI candidates without a source mapping',
    'invoke-native': 'Call a signature-checked original flat32 near-return routine at a caller-qualified boundary',
    'capture-native-call': 'Observe an original near call, its actual inputs, return and bounded continuation',
    'invoke-captured-call': 'Replay an observed original call in its live runtime without Save/Load UI input',
    'native-capture-watch': 'Keep owned candidate callsite breakpoints armed across separate UI actions; explicitly finish a hit',
    'work-queue': 'Add small dependent tasks, publish facts and inspect ready work',
    'run-work': 'Execute one explicitly selected ready operation; never automatically retry effects',
    'operation-goal': 'Validate a formal UIL operation goal, propagate required UDL recovery work backward and optionally feed the queue',
    'record-frontier': 'Inventory labeled files and surface independent repeating-record work beside runtime blockers',
    'record-rows': 'Read bounded raw-preserving rows from one explicitly identified file',
    'sample-contexts': 'Sample short normal-speed execution contexts while preserving debugger stops',
    'capture-action': 'Retain a named recipe of existing verbs; optionally execute once with before/after frames',
    'observe-state': 'Record an explicit scene/state observation; never inferred from a successful click',
    'close': 'Close the owned debugger and project',
}
MAX_REQUEST_BYTES = 1024 * 1024

_SAVE_INSPECTORS = frozenset({'serializer-candidates', 'serializer-discovery'})


def _check_save_request(verb, params, root):
    """Preflight even nested Rust-DOS steps without starting a RAM capture."""
    options = dict(params)
    if type(options.pop('summary', True)) is not bool:
        raise ValueError('summary must be boolean')
    candidates = verb == 'serializer-candidates'
    output = options.pop('output', None if candidates else 'evidence/serializer-discovery.json')
    if not (candidates and output is None):
        if (not isinstance(output, (str, Path)) or not str(output).strip()
                or '\x00' in str(output) or Path(output).name in ('', '..')):
            raise ValueError('output must name a file')
        destination = root / output
        try:
            if destination.exists() and not destination.is_file():
                raise ValueError('output must name a file')
        except OSError as error:
            raise ValueError('Cannot inspect the output path') from error
    if candidates:
        from .serializer_candidates import extract_serializer_candidates as analyze, _candidate_inputs as validate
        if options.get('address_space', 'linear32') != 'linear32':
            raise ValueError('Rust-DOS save inspection needs linear32 addresses')
    else:
        from .serializer_discovery import discover_serializer_calls as analyze, _discovery_inputs as validate
        if options.get('code_ranges') is not None and not options['code_ranges']:
            raise ValueError('code_ranges must select at least one range')
    bound = inspect.signature(analyze).bind(None, **options)
    bound.apply_defaults()
    del bound.arguments['read_bytes']
    validate(**bound.arguments)


class SamplingInterrupted(ValueError):
    """Leave the guest paused and expose partial results to a composed caller."""

    def __init__(self, samples):
        self.samples = samples
        super().__init__(f"Context sampling ended with status {samples['status']}. Inspect the retained stop.")


class FrameExpectationError(ValueError):
    """A failed comparison with retained, JSON-ready observation evidence."""

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        frame = diagnostic['frame']
        super().__init__(f"frame expectation failed: {diagnostic['reason']}; "
                         f"mean_error={diagnostic['mean_error']}; "
                         f"frame={frame.get('path') or frame.get('artifact')}")


class RunInterrupted(RuntimeError):
    def __init__(self, result):
        self.result = result
        super().__init__('QEMU stopped during an action. Inspect the stop before continuing')


class SessionClickError(RuntimeError):
    """Keep the pre-click image if dispatch ends without a reliable reply."""

    def __init__(self, target, error):
        self.target = target
        super().__init__(f'Unconfirmed session click. {error}')


class _FrameExportError(RuntimeError):
    def __init__(self, frame, error):
        self.frame = frame
        super().__init__(str(error))


def _parameter_contract(function, *, skip=(), skip_first=False):
    """Expose accepted keyword names so discovery does not require source reading."""
    required, optional = [], {}
    try:
        parameters = list(inspect.signature(function).parameters.items())
    except (TypeError, ValueError):
        return {'unavailable': 'callable has no inspectable signature'}
    for name, parameter in parameters[1:] if skip_first else parameters:
        if name in skip or parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        if parameter.default is parameter.empty:
            required.append(name)
        else:
            try:
                json.dumps(parameter.default, allow_nan=False)
                optional[name] = parameter.default
            except (TypeError, ValueError):
                optional[name] = {'default_repr': repr(parameter.default)}
    return {'required': required, 'optional': optional}


def _bounded(value, label, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f'{label} must be an integer in 1..{maximum}')


def _record_frontier_summary(result):
    """Bound previews, not the retained analysis or its unknown observations."""
    def counts(rows):
        return dict(Counter(row['kind'] for row in rows))

    def omitted(total, shown):
        return {'total': total, 'returned': shown, 'omitted': max(0, total - shown)}

    changes = [row for row in result['changes'] if row['kind'] != 'same_bytes']
    change_preview = []
    for row in changes[:12]:
        source = row['after'] or row['before']
        change_preview.append({'source_label': source['label'], 'path': source['path'],
                               'relative_path': row['relative_path'], 'kind': row['kind'],
                               'before_size': row['before']['size'] if row['before'] else None,
                               'after_size': row['after']['size'] if row['after'] else None})
    shared = sorted(result['shared_record_counts'], key=lambda row: (
        -sum(file['name_supported'] for file in row['files']),
        -len(row['files']), -row['record_count']))
    shared_preview = []
    for row in shared[:4]:
        files = sorted(row['files'], key=lambda file: not file['name_supported'])
        shared_preview.append({key: row[key] for key in
                               ('source_label', 'source_root', 'record_count', 'basis')} | {
            'files': files[:6], 'file_preview': omitted(len(files), min(6, len(files)))})
    tasks = []
    for row in result['ready_tasks'][:8]:
        task = {key: value for key, value in row.items() if key not in ('candidate', 'also_sources')}
        candidate = row['candidate']
        task['candidate'] = ({key: value for key, value in candidate.items() if key != 'examples'} | {
            'examples': candidate['examples'][:2],
            'examples_omitted': max(0, len(candidate['examples']) - 2)}) if candidate else None
        if row.get('also_sources'):
            task['also_sources'] = row['also_sources'][:4]
            task['also_sources_omitted'] = max(0, len(row['also_sources']) - 4)
        tasks.append(task)
    return {'format': 'fdisbull-record-frontier-summary-1', 'status': result['status'],
            'sources': [{'label': source['label'], 'root': source['path'],
                         'files': len(source['files']), 'files_truncated': source['files_truncated'],
                         'errors': len(source['errors'])} for source in result['sources']],
            'change_counts': counts(result['changes']), 'changes': change_preview,
            'source_comparisons': [{'before_label': row['before_label'], 'after_label': row['after_label'],
                                   'change_counts': counts(row['files'])}
                                  for row in result['source_comparisons']],
            'shared_record_counts': shared_preview, 'ready_tasks': tasks,
            'blocked_tasks': result['blocked_tasks'], 'errors': result['errors'][:8],
            'limits': result['limits'],
            'previews': {'non_same_changes': omitted(len(changes), len(change_preview)),
                         'shared_record_counts': omitted(len(shared), len(shared_preview)),
                         'ready_tasks': omitted(result['limits']['ready_tasks_total'], len(tasks)),
                         'errors': omitted(len(result['errors']), min(8, len(result['errors'])))},
            'claim': 'Bounded previews; omitted rows remain in the raw artifact. Layouts and shared counts are candidates.'}


@contextmanager
def _action_import_path(path):
    # Only this explicitly trusted source directory, never automatic game discovery.
    entry = str(path)
    sys.path.insert(0, entry)
    try:
        yield
    finally:
        if entry in sys.path:
            sys.path.remove(entry)


class ZContext:
    """Persistent target state and existing owned runtime operations."""

    def __init__(self, controller, project, session, root):
        self._controller = controller
        self.p = project
        self.d = session
        self.root = root
        self.state = {}
        self._session_slots = {}
        self.request_started_ns = None

    def invoke(self, verb, **params):
        """Compose an action using this request's already loaded generation."""
        return self._controller._invoke(verb, params)

    def call(self, method, params=None):
        self._controller._require_available('call')
        if not isinstance(method, str) or not method.strip():
            raise ValueError('method must be a nonempty backend method name')
        if params is not None and not isinstance(params, dict):
            raise ValueError('raw call params must be an object')
        if params and 'session_id' in params:
            raise ValueError('the controller supplies its owned session_id')
        if self._session_backend() == 'qemu-dos':
            from .z_qemu import check_read
            check_read(method, params)
            return self.d.call(method, {'session_id': self.d.session_id, **(params or {})})
        if self._session_backend() == 'rust-dos':
            from .z_rust_call import call
            return call(self.d, method, params)
        if method == 'agent.capabilities' and self._session_backend() == 'dosbox':
            from .debugger import DebugSession

            if isinstance(self.d, DebugSession):
                # This is a connection-level query. The regular session
                # request would add session_id, which DOSBox-X rejects.
                from copy import deepcopy

                if self.d.closed or params:
                    raise ValueError('agent.capabilities needs an open session and no arguments')
                return deepcopy(self.d.rpc.capabilities)
        return self.d.call(method, params)

    def _session_backend(self):
        return getattr(self.d, 'backend_name', None) or getattr(self.d, 'metadata', {}).get('backend', 'dosbox')

    def _session_identity(self, reply):
        if reply.get('run', self.d.run_id) != self.d.run_id:
            raise ValueError('Debugger reply belongs to a different run')
        if 'session_id' in reply and getattr(self.d, 'session_id', reply['session_id']) != reply['session_id']:
            raise ValueError('Debugger reply belongs to a different session')
        return {'backend': self._session_backend(), 'run': self.d.run_id}

    def session_status(self):
        """Preserve each debugger's native state and revision vocabulary."""
        if self._session_backend() == 'qemu-dos':
            result = self.d.call('session.status', {'session_id': self.d.session_id})
        else:
            result = self.d.status()
        keys = ('version', 'live', 'state', 'session_id', 'state_revision', 'state_seq', 'stop_seq',
                'paused', 'cpu_mode', 'guest_time_ns')
        compact = {**self._session_identity(result), 'slots': sorted(self._session_slots),
                   **{k: result[k] for k in keys if k in result}}
        if compact['backend'] == 'qemu-dos':
            compact['machine_state'] = result['machine_state']
            if 'last_stop' in result:
                compact['stop_reason'] = result['last_stop']['kind']
                if 'guest_exit' in result['last_stop']:
                    compact['guest_exit'] = result['last_stop']['guest_exit']
        if compact['backend'] == 'rust-dos':
            stop = result.get('stop') or {}
            if 'reason' in stop:
                compact['stop_reason'] = stop['reason']
            activity = result.get('activity') or {}
            if 'emulated_ns' in activity:
                compact['guest_time_ns'] = activity['emulated_ns']
        return compact

    def session_keyboard(self):
        if self._session_backend() == 'qemu-dos':
            from .z_qemu import keyboard
            return keyboard(self.d)
        result = self.d.keyboard_state()
        keyboard = result['keyboard']
        keys = ('pending_events', 'owned_keys', 'queued_guest_ms', 'frame_keys')
        return {**self._session_identity(result), 'keyboard': {k: keyboard[k] for k in keys if k in keyboard}}

    def _check_press(self, key, *, modifiers=()):
        if self._session_backend() == 'qemu-dos':
            from .qemu_keyboard_press import validate_keyboard_press_parameters
            validate_keyboard_press_parameters(key, modifiers=modifiers)
            return
        from .keyboard_input import validate_keyboard
        validate_keyboard(key=key, modifiers=modifiers)
        if self._session_backend() == 'rust-dos':
            from .rust_dos_keyboard import validate_guest_chord
            validate_guest_chord(key, modifiers)

    def session_press(self, key, *, modifiers=()):
        self._check_press(key, modifiers=modifiers)
        if self._session_backend() == 'qemu-dos':
            from .z_qemu import keyboard
            return keyboard(self.d, key=key, modifiers=modifiers)
        result = self.d.keyboard_press(key, modifiers=modifiers)
        return {**self._session_identity(result), 'key': key, 'modifiers': list(modifiers),
                **self._input_receipt(result)}

    @staticmethod
    def _input_receipt(result):
        keys = ('op', 'queued', 'held', 'delivered', 'pacing', 'accepted', 'delivery',
                'queued_guest_ms', 'pending_input_events')
        return {k: result[k] for k in keys if k in result}

    def _check_click(self, x, y, cell_grid, *, button='left', hold_ms=80, placement='center', **options):
        if self._session_backend() == 'qemu-dos':
            from .z_qemu_mouse import check_click
            check_click(x, y, cell_grid, button=button, hold_ms=hold_ms, placement=placement, **options)
            return
        if options:
            raise ValueError('Unexpected session-click options')
        from .screenshot_grid import validate_frame_click
        if cell_grid is None:
            raise ValueError('session-click requires a cell_grid')
        validate_frame_click(x, y, backend=self._session_backend(), cell_grid=cell_grid,
                             button=button, hold_ms=hold_ms, placement=placement)

    def session_click(self, x, y, cell_grid, *, button='left', hold_ms=80, placement='center', **options):
        """Only the explicit observed INT 33h delivery runs QEMU during the click."""
        if self._session_backend() == 'qemu-dos':
            from .z_qemu_mouse import click
            return click(self, x, y, cell_grid, button=button, hold_ms=hold_ms, placement=placement, **options)
        self._check_click(x, y, cell_grid, button=button, hold_ms=hold_ms, placement=placement, **options)
        shot = self._capture_frame(f'click-{time.monotonic_ns()}.png', stationary=True, check_owner=True)
        if (not isinstance(shot.get('artifact'), str) or not shot['artifact']
                or not isinstance(shot.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', shot['sha256'])
                or 'width' not in shot or 'height' not in shot):
            raise ValueError('Missing click frame evidence')
        from .screenshot_grid import click_target
        px, py, cell = click_target(cell_grid, x, y, shot, placement=placement, backend=self._session_backend())
        binding = {'mode_id': shot.get('mode_id')}
        if self._session_backend() == 'rust-dos' or 'frame_id' in shot:
            binding['frame_id'] = shot.get('frame_id')
        if any(type(value) is not int or not 0 <= value < (1 << 53) for value in binding.values()):
            raise ValueError('Missing or invalid click frame identity')
        target = dict(backend=self._session_backend(), run=self.d.run_id, x=px, y=py, cell=cell, placement=placement,
                      button=button, hold_ms=hold_ms, frame=shot, frame_phase='before_queued_click')
        try:
            result = self.d.click(px, py, button=button, hold_ms=hold_ms, **binding)
            self._session_identity(result)
            for key, expected in dict(binding, x=px, y=py, button=button).items():
                if key in result and (type(result[key]) is not type(expected) or result[key] != expected):
                    raise ValueError(f'Click receipt disagrees on {key}')
            if target['backend'] == 'rust-dos':
                held, delivered = result.get('held'), result.get('delivered')
                if type(held) is not bool or type(delivered) is not bool or held == delivered:
                    raise ValueError('Expected a held or delivered click')
                if held and (type(result.get('op')) is not int or
                             type(result.get('queued')) is not int or result['queued'] <= 0):
                    raise ValueError('Missing queued click identity or count')
            elif result.get('accepted') is not True:
                raise ValueError('Missing click acceptance')
        except Exception as error:
            raise SessionClickError(target, error) from error
        return dict(target, click=self._input_receipt(result))

    @staticmethod
    def _check_slot(slot, *, replace=False):
        if not isinstance(slot, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', slot):
            raise ValueError('Use 1..64 ASCII letters, digits, underscores or hyphens for a slot name. '
                             'Start with a letter or digit.')
        if type(replace) is not bool:
            raise ValueError('replace must be boolean')

    def session_save(self, slot, *, replace=False):
        self._check_slot(slot, replace=replace)
        if slot in self._session_slots and not replace:
            raise ValueError('Slot already exists in this controller. Use replace=true to save a new checkpoint')
        if self._session_backend() == 'rust-dos' and (
                self.state.get('native_contract_pending') or self.state.get('native_call_pending')):
            raise ValueError('Do not save an interrupted caller as a recovery point')
        if self._session_backend() == 'qemu-dos':
            from .z_qemu import checkpoint
            result = checkpoint(self.d)
        else:
            result = self.d.save_state()
        owner = self._session_identity(result)
        artifact, digest = result.get('artifact'), result.get('sha256')
        if (not isinstance(artifact, str) or not artifact or not isinstance(digest, str)
                or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            raise ValueError('Checkpoint is missing its artifact or SHA-256')
        # Publish the new binding only after the owning session saved it.
        saved = dict(owner, slot=slot, artifact=artifact, sha256=digest,
                     disk_restore=owner['backend'] == 'qemu-dos')
        if saved['disk_restore']:
            saved.update(disk_scope='private guest disk', host_files_restored=False)
        self._session_slots[slot] = self.d, saved
        return saved.copy()

    def session_restore(self, slot):
        self._check_slot(slot)
        if slot not in self._session_slots:
            raise ValueError('Unknown checkpoint slot in this controller')
        session, saved = self._session_slots[slot]
        if self.d is not session or self.d.run_id != saved['run'] or self._session_backend() != saved['backend']:
            raise ValueError('Checkpoint belongs to another debugger run')
        if saved['backend'] == 'rust-dos' and self.state.get('native_capture_watch'):
            from .z_rust_watch import _INACTIVE
            if self.state['native_capture_watch'].get('phase') not in _INACTIVE:
                raise ValueError('Cancel the active capture watch before restoring')
        if saved['backend'] == 'qemu-dos':
            from .z_qemu import checkpoint
            result = checkpoint(self.d, saved)
        else:
            options = {'expected_sha256': saved['sha256']} if saved['backend'] == 'rust-dos' else {}
            result = self.d.load_state(saved['artifact'], **options)
        self._session_identity(result)
        if result.get('artifact') != saved['artifact'] or result.get('sha256', saved['sha256']) != saved['sha256']:
            raise ValueError('Debugger returned a different checkpoint artifact')
        if saved['backend'] == 'rust-dos':
            # Retain earlier evidence but retire all authority over that
            # guest. Only a verified load can end a pending frame here.
            keys = ('native_call_pending', 'native_contract_pending', 'native_capture_pending',
                    'native_capture_watch', 'native_call_contracts')
            history = {k: self.state.pop(k) for k in keys if k in self.state}
            if history:
                self.state.setdefault('retired_guest_calls', []).append(history)
        keys = ('breakpoints_cleared', 'input_leases_cleared', 'check_files', 'state_revision', 'state_seq',
                'framebuffer')
        if saved['backend'] == 'qemu-dos':
            keys += ('source_binding_restored', 'checkpoint_epoch', 'session_id', 'previous_session_id')
        return {**saved, 'authored_state_restored': False, **{k: result[k] for k in keys if k in result}}

    def _check_run(self, *, guest_ms, timeout_ms=10000, fast_forward=True, stop_on_hook=False):
        _bounded(guest_ms, 'guest_ms', 3600000)
        _bounded(timeout_ms, 'timeout_ms', 600000)
        if type(fast_forward) is not bool or type(stop_on_hook) is not bool:
            raise ValueError('fast_forward and stop_on_hook must be boolean')
        if self._session_backend() == 'qemu-dos':
            from .qemu_dos_run import validate_run
            validate_run(self.d, guest_ms=guest_ms, timeout_ms=timeout_ms, stop_on_hook=stop_on_hook)

    def _check_run_result(self, verb, result):
        if (verb == 'run' and self._session_backend() == 'qemu-dos'
                and (result['outcome'] != 'guest_time'
                     or result.get('input_delivery', {}).get('requires_resolution'))):
            raise RunInterrupted(result)

    def run(self, *, guest_ms, timeout_ms=10000, fast_forward=True, stop_on_hook=False):
        """Guest time is required. Host time and input hold are separate limits."""
        self._check_run(guest_ms=guest_ms, timeout_ms=timeout_ms, fast_forward=fast_forward, stop_on_hook=stop_on_hook)
        if self._session_backend() == 'qemu-dos':
            from .z_qemu import run
            return run(self.d, guest_ms=guest_ms, timeout_ms=timeout_ms,
                       fast_forward=fast_forward, stop_on_hook=stop_on_hook)
        result = self.d.run(guest_ms=guest_ms, timeout_ms=timeout_ms,
                            fast_forward=fast_forward, stop_on_hook=stop_on_hook)
        keys = ('outcome', 'timed_out', 'requested_guest_ms', 'guest_elapsed_ms',
                'host_elapsed_ms', 'fast_forward', 'stop', 'hook_hits')
        if getattr(self.d, 'backend_name', None) == 'rust-dos':
            keys += ('guest_start_ns', 'guest_stop_ns', 'guest_boundary_delta_ns',
                     'fast_forward_requested', 'fast_forward_effective')
        return {key: result[key] for key in keys if key in result}

    def _capture_frame(self, name, *, stationary=False, check_owner=False):
        screenshot = self.d.screenshot
        # A screenshot policy can run the guest. Suppress it for an
        # expectation without changing the policy or retrying a capture.
        params = {}
        if stationary and (hasattr(self.d, 'screenshot_hooks') or
                           'hooks' in inspect.signature(screenshot).parameters):
            params['hooks'] = False
        if check_owner and not params:
            raise ValueError('A click requires stationary frame capture')
        result = screenshot(name, **params)
        if check_owner:
            self._session_identity(result)
        frame = {key: result[key] for key in ('artifact', 'name', 'sha256') if key in result}
        metadata = result.get('metadata', {})
        if check_owner and 'video_mode' in metadata:
            frame['video_mode'] = metadata['video_mode']
        frame.update({key: metadata[key] for key in
                      ('width', 'height', 'frame_id', 'mode_id', 'captured_ticks')
                      if key in metadata})
        if params:
            frame['hooks'] = False
        return frame

    @staticmethod
    def _check_frame(name=None, *, output=None, grid=None, boxes=None):
        if name is not None and not isinstance(name, str):
            raise ValueError('Frame name must be a string')
        if output is not None:
            Path(output)
        if grid is not None:
            from .z_capture import validate_grid
            validate_grid(grid, boxes if boxes is not None else ())

    def frame(self, name=None, *, output=None, grid=None, boxes=None):
        self._check_frame(name, output=output, grid=grid, boxes=boxes)
        name = name or f'z-frame-{time.monotonic_ns()}.png'
        frame = self._capture_frame(name)
        if output is not None or grid is not None:
            output = output or f'evidence/{name}'
            destination = Path(output)
            if not destination.is_absolute():
                destination = self.root / destination
            self.p.debug_export(frame['artifact'], destination)
            frame['path'] = str(destination)
            if grid is not None:
                from .z_capture import coordinate_grid
                frame['grid'] = coordinate_grid(destination, destination.with_name(destination.stem + '-grid.png'),
                                                spacing=grid, boxes=boxes or ())
        return frame

    def dos_click(self, x, y, **options):
        """Use the shared DOS helper without copying its target-input mechanics."""
        self._controller._require_available('call')
        if self._session_backend() == 'rust-dos':
            raise ValueError('Use session-click for Rust-DOS mouse input')
        from .z_dos import click_at_dos_mouse_poll
        return click_at_dos_mouse_poll(self.d, x, y, **options)

    @staticmethod
    def _check_expectation(reference, box, *, max_mean_error=0, comparison='native', cursor_band=None):
        if (not isinstance(box, (list, tuple)) or len(box) != 4
                or any(type(value) is not int for value in box)
                or not 0 <= box[0] < box[2] or not 0 <= box[1] < box[3]):
            raise ValueError('box must be integer [left, top, right, bottom] with positive area')
        if (type(max_mean_error) not in (int, float) or not 0 <= max_mean_error <= 255
                or not math.isfinite(max_mean_error)):
            raise ValueError('max_mean_error must be a finite number in 0..255')
        if type(comparison) is not str or comparison not in _FRAME_COMPARISONS:
            raise ValueError('comparison must be one of ' + ', '.join(_FRAME_COMPARISONS))
        if comparison != 'native' and max_mean_error != 0:
            raise ValueError('A logical comparison requires max_mean_error=0')
        if comparison != 'native':
            width, height = LOGICAL_SIZES[comparison.split('-')[0]]
            if box[2] > width or box[3] > height:
                raise ValueError(f'box extends outside the logical {width}×{height} screen')
        if cursor_band is not None:
            from .z_vga import cursor_region
            cursor_region(cursor_band, box, comparison)
        # An earlier frame step can create this file during playback.
        return Path(reference)

    def expect_frame(self, reference, box, *, max_mean_error=0, comparison='native', cursor_band=None):
        """Check a stable rectangle without advancing the guest or sending input."""
        reference = self._check_expectation(reference, box, max_mean_error=max_mean_error,
                                            comparison=comparison, cursor_band=cursor_band)
        if not reference.is_absolute():
            reference = self.root / reference
        stem = f'expect-frame-{time.monotonic_ns()}'

        def capture():
            shot = self._capture_frame(stem + '.png', stationary=True)
            destination = self.root / 'evidence' / (stem + '.png')
            try:
                self.p.debug_export(shot['artifact'], destination)
            except (OSError, ValueError, RuntimeError) as error:
                raise _FrameExportError(shot, error) from error
            return dict(shot, path=str(destination))

        try:
            if comparison == 'native':
                result = self._compare_native(reference, box, max_mean_error, capture)
            elif comparison.startswith('text80-'):
                from .z_vga import compare_text80
                result = compare_text80(reference, box, comparison, capture, cursor_band=cursor_band)
            elif comparison.startswith('mode13h-'):
                from .z_vga import compare_mode13h
                result = compare_mode13h(reference, box, comparison, capture)
            else:
                from .z_vga import compare_planar
                result = compare_planar(reference, box, comparison, capture)
        except _FrameExportError as error:
            result = dict(matched=False, reason='export_failed', detail=str(error),
                          reference=str(reference), comparison=comparison, box=list(box),
                          frame=error.frame, mean_error=None, max_mean_error=max_mean_error)
            if cursor_band is not None:
                from .z_vga import cursor_region
                result.update(cursor_band=cursor_region(cursor_band, box, comparison), strict_match=None)
        try:
            path = self._retain_analysis('frame_expectation', result, f'evidence/{stem}.json')
        except OSError as error:
            # The image can still be recovered from the project. Keep
            # the original failure and its artifact in the JSON reply.
            result['diagnostic_write_error'] = str(error)
            if result['matched']:
                result.update(matched=False, reason='diagnostic_write_failed')
            raise FrameExpectationError(result) from error
        result = result | {'path': path}
        if not result['matched']:
            raise FrameExpectationError(result)
        return result

    @staticmethod
    def _compare_native(reference, box, max_mean_error, capture):
        from PIL import Image, ImageChops, ImageStat

        with Image.open(reference) as expected:
            reference_size = expected.size
            if box[2] > expected.width or box[3] > expected.height:
                raise ValueError('box extends outside the reference image')
            expected_crop = expected.convert('RGB').crop(box)
        frame = capture()
        result = {'matched': False, 'reference': str(reference), 'box': list(box),
                  'metric': 'mean absolute RGB channel error, 0..255',
                  'mean_error': None, 'max_mean_error': max_mean_error,
                  'reference_size': list(reference_size), 'frame': frame,
                  'claim': 'Stored frame rectangle comparison only; no semantic scene label is inferred.'}
        with Image.open(frame['path']) as actual:
            result['frame_size'] = list(actual.size)
            if actual.size != reference_size:
                result['reason'] = 'image_size_mismatch'
            else:
                difference = ImageChops.difference(actual.convert('RGB').crop(box), expected_crop)
                result['mean_error'] = sum(ImageStat.Stat(difference).mean) / 3
                result['matched'] = result['mean_error'] <= max_mean_error
                result['reason'] = 'within_threshold' if result['matched'] else 'mean_error_exceeded'
        return result

    def _retain_analysis(self, key, result, output):
        self.state[key] = result
        if output is None:
            return None
        destination = Path(output)
        if not destination.is_absolute():
            destination = self.root / destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(result, indent=2) + '\n'
        if (key in ('native_contract', 'native_contract_partial', 'native_replay')
                and self._session_backend() == 'rust-dos'):
            # A different report may have appeared since preflight. Keep
            # the observed result in memory without replacing that file.
            with destination.open('x') as stream:
                stream.write(payload)
        else:
            destination.write_text(payload)
        return str(destination)

    def _retain_save(self, key, result, output):
        if output is None or self._session_backend() != 'rust-dos':
            return self._retain_analysis(key, result, output)
        from tempfile import NamedTemporaryFile

        # A failed write must leave both the old report and ctx.state intact.
        path = self.root / output
        destination = path.resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', dir=destination.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(result, stream, indent=2)
                stream.write('\n')
            temporary.replace(destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.state[key] = result
        return str(path)

    def _analyze_save(self, verb, analyze, output, options):
        if self._session_backend() == 'rust-dos':
            _check_save_request(verb, dict(options, output=output), self.root)
            session = self.d
            with session._serializer_reader() as read_bytes:
                result = analyze(read_bytes, **options)
            if self.d is not session:
                raise ValueError('Controller changed session during save inspection')
            return result

        from .z_dos import read_linear

        def read_bytes(address, size):
            return base64.b64decode(read_linear(self.d, address, size)['data_base64'], validate=True)

        return analyze(read_bytes, **options)

    def serializer_candidates(self, *, summary=False, output=None, **options):
        """Analyze explicit native code ranges and known serializer register ABIs."""
        self._controller._require_available('serializer-candidates')
        from .serializer_candidates import extract_serializer_candidates, summarize_serializer_candidates

        if type(summary) is not bool:
            raise ValueError('summary must be boolean')
        result = self._analyze_save('serializer-candidates', extract_serializer_candidates, output, options)
        path = self._retain_save('serializer_candidates', result, output)
        reply = summarize_serializer_candidates(result) if summary else result
        return reply | {'path': path} if path is not None else reply

    def observe_state(self, state, observation):
        if not isinstance(state, dict) or not state or not isinstance(observation, (str, dict)) or not observation:
            raise ValueError('state needs explicit values and a nonempty observation or evidence reference')
        self.state.update(state)
        return {'state': state, 'observation': observation, 'source': 'caller observation'}

    def serializer_discovery(self, *, summary=True, output='evidence/serializer-discovery.json', **options):
        self._controller._require_available('serializer-discovery')
        from .serializer_discovery import discover_serializer_calls

        if type(summary) is not bool:
            raise ValueError('summary must be boolean')
        result = self._analyze_save('serializer-discovery', discover_serializer_calls, output, options)
        destination = self._retain_save('serializer_discovery', result, Path(output))
        if not summary:
            return {**result, 'path': destination}
        compact = {key: result[key] for key in ('format', 'address_space', 'status', 'anchors', 'callers',
                                               'serializer_targets', 'issues', 'next_step', 'scope')}
        return compact | {'path': destination, 'reference_count': len(result['references']),
                          'call_count': len(result['calls'])}

    def invoke_native(self, **options):
        self._controller._require_available('invoke-native')
        if self._session_backend() == 'rust-dos':
            from .z_rust_invoke import invoke_native
        else:
            from .z_native import invoke_native
        return invoke_native(self, **options)

    def _work_queue(self):
        from .z_queue import DependencyQueue
        return DependencyQueue.load(self.root / 'work.z.json')

    def native_capture_watch(self, op='status', **options):
        self._controller._require_available('native-capture-watch')
        if self._session_backend() == 'rust-dos':
            from .z_rust_watch import native_capture_watch
            from .z_rust_requests import validate
            validate('native-capture-watch', dict(op=op, **options), self.root)
        else:
            from .z_capture_watch import native_capture_watch
        return native_capture_watch(self, op=op, **options)

    def operation_goal(self, document, goal, *, available=None, enqueue=False, output=None):
        from .operation_goals import load_operation_goals, plan_operation, queue_frontier
        if type(enqueue) is not bool:
            raise ValueError('enqueue must be boolean')
        if isinstance(document, str):
            path = Path(document)
            document = load_operation_goals(path if path.is_absolute() else self.root / path)
        queue = self._work_queue()
        facts = queue.snapshot()['facts']
        if available is None:
            available = list(facts)
        plan = plan_operation(document, goal, available=available)
        frontier = queue_frontier(plan)
        if enqueue:
            # The frontier is data only: validate the whole merge in memory
            # before atomically replacing the retained queue.
            destination = queue.path
            staged = type(queue)()
            staged._state = queue.snapshot()
            queue = staged
            # Add declared producers before publishing their result facts.
            existing = queue.snapshot()['tasks']
            for task in frontier['tasks']:
                if task['id'] in existing:
                    previous = existing[task['id']]
                    if any(previous[key] != task[key] for key in ('requires', 'produces')):
                        raise ValueError('existing queue task has a different operation-goal definition')
                else:
                    queue.add_task(**task)
            for fact in frontier['facts']:
                queue.publish(**fact)
            queue.save(destination)
        output = output or f'evidence/operation-goal-{time.monotonic_ns()}.json'
        path = self._retain_analysis('operation_goal', plan, output)
        return {'format': plan['format'], 'goal': goal, 'definition_sha256': plan['definition_sha256'],
                'path': path, 'ready': plan['ready'][:16], 'blocked': plan['blocked'][:16],
                'ready_total': len(plan['ready']), 'blocked_total': len(plan['blocked']),
                'known_block_count': len(plan['known_blocks']), 'coverage': plan['coverage'],
                'enqueued': enqueue, 'queue': queue.summary() if enqueue else None,
                'scope': plan['scope']}

    def work_queue(self, op='status', **options):
        queue = self._work_queue()
        methods = {'add': 'add_task', 'publish': 'publish', 'claim': 'claim',
                   'complete': 'complete', 'fail': 'fail', 'retry': 'retry'}
        if op in ('status', 'ready'):
            if options:
                raise ValueError('status and ready take no extra parameters')
            return queue.summary() if op == 'status' else {'ready': queue.ready()}
        if op not in methods:
            raise ValueError('op must be add, publish, claim, complete, fail, retry, ready or status')
        result = getattr(queue, methods[op])(**options)
        return {'result': result, 'queue': queue.summary()}

    def _publish_native_contract(self, name, contract, path):
        queue = self._work_queue()
        # Only observed outputs release dependents. A decoded target is not a
        # successful return, and an observed return is not scene initialization.
        if contract.get('entry_conditions', {}).get('registers'):
            queue.publish('native-entry:' + name, {'path': path}, evidence=path)
        if contract.get('return_registers'):
            queue.publish('native-call:' + name, {'path': path}, evidence=path)
        if any(row.get('after_registers') for row in contract.get('continuation', [])):
            queue.publish('native-continuation:' + name, {'path': path}, evidence=path)
        changes = contract.get('argument_changes', {})
        if changes.get('bytes_changed', 0):
            queue.publish('native-buffer-change:' + name,
                {'path': path, 'sampled_bytes_changed': changes['bytes_changed']}, evidence=path)

    def capture_native_call(self, name, callsite, code_selector, *, trigger=None,
                            summary=True, output=None, **options):
        self._controller._require_available('capture-native-call')
        if self._session_backend() == 'rust-dos':
            from .z_rust_near import capture_native_call
            from .z_rust_requests import validate
            validate('capture-native-call', dict(name=name, callsite=callsite, code_selector=code_selector,
                                                 summary=summary, output=output, trigger=trigger, **options), self.root)
            if trigger is not None:
                from .z_rust_requests import bind_trigger
                bind_trigger(self, trigger, self._controller._active_actions)
                self._controller._check_session_plan([trigger])
        else:
            from .z_call_contract import capture_native_call
        from .z_argument_changes import summarize_argument_changes
        if type(summary) is not bool:
            raise ValueError('summary must be boolean')
        if trigger is not None:
            if (not isinstance(trigger, dict) or set(trigger) - {'verb', 'params'}
                    or not isinstance(trigger.get('verb'), str)
                    or not isinstance(trigger.get('params', {}), dict)):
                raise ValueError('trigger needs verb and optional params')
            action = lambda: self.invoke(trigger['verb'], **trigger.get('params', {}))
        else:
            action = None
        previous = self.state.get('native_capture_pending')
        try:
            contract = capture_native_call(self, name, callsite, code_selector, trigger=action, **options)
        except Exception:
            partial = self.state.get('native_capture_pending')
            if partial and partial is not previous and partial.get('name') == name:
                partial['argument_changes'] = summarize_argument_changes(partial)
                path = self._retain_analysis('native_contract_partial', partial,
                    output or f'evidence/native-contract-partial-{time.monotonic_ns()}.json')
                self._publish_native_contract(name, partial, path)
            raise
        contract['argument_changes'] = summarize_argument_changes(contract)
        output = output or f'evidence/native-contract-{time.monotonic_ns()}.json'
        path = self._retain_analysis('native_contract', contract, output)
        self._publish_native_contract(name, contract, path)
        if not summary:
            return contract | {'path': path}
        entry = contract.get('entry_conditions', {})
        return {key: value for key, value in contract.items() if key not in (
            'entry_conditions', 'arguments', 'post_arguments', 'continuation', 'return_registers')} | {
            'path': path, 'entry_conditions': {key: value for key, value in entry.items()
                                               if key not in ('registers', 'stack')},
            'arguments': [{'register': row['register'], 'value': row['value'],
                           'c_string': (row.get('pointer_hypothesis') or {}).get('c_string'),
                           'pointer_read_error': row.get('pointer_read_error')}
                          for row in contract.get('arguments', [])],
            'continuation': [row['instruction'] for row in contract.get('continuation', [])],
            'returned_eax': contract.get('return_registers', {}).get('general', {}).get('eax')}

    def invoke_captured_call(self, name=None, *, contract=None, output=None, **options):
        self._controller._require_available('invoke-captured-call')
        if self._session_backend() == 'rust-dos':
            from .z_rust_invoke import invoke_captured_call
            from .z_rust_requests import validate
            validate('invoke-captured-call', dict(name=name, contract=contract, output=output, **options), self.root)
        else:
            from .z_call_contract import invoke_captured_call
        if contract is None:
            contract = self.state.get('native_call_contracts', {}).get(name)
            if contract is None:
                raise ValueError('unknown captured name; pass an existing contract path or capture in this owner')
        elif isinstance(contract, str):
            source = Path(contract)
            contract = json.loads((source if source.is_absolute() else self.root / source).read_text())
        if (self._session_backend() == 'rust-dos' and name is not None
                and (not isinstance(contract, dict) or name != contract.get('name'))):
            raise ValueError('Replay name differs from the recorded observation')
        result = invoke_captured_call(self, contract, **options)
        output = output or f'evidence/native-replay-{time.monotonic_ns()}.json'
        path = self._retain_analysis('native_replay', result, output)
        key = name or contract['name']
        self._work_queue().publish('native-replay:' + key, {'path': path}, evidence=path)
        return result | {'path': path}

    def run_work(self, id=None):
        queue = self._work_queue()
        ready = queue.ready()
        if id is None:
            if not ready:
                return {'status': 'no_ready_work', 'queue': queue.summary()}
            id = ready[0]['id']
        for candidate in ready:
            if candidate['id'] == id and candidate.get('operation'):
                self._controller._require_available(candidate['operation']['verb'])
                self._controller._check_session_plan([candidate['operation']], claimed=id)
                break
        task = queue.claim(id)
        operation = task.get('operation')
        if operation and operation['verb'] in ('run-work', 'close'):
            queue.fail(id, 'queue operations cannot recursively run work or close the owner')
            raise ValueError('recursive run-work and close are not queue operations')
        if not operation:
            queue.fail(id, 'task has no executable operation; use explicit claim/complete for manual work')
            raise ValueError('selected task has no operation')
        try:
            result = self.invoke(operation['verb'], **operation.get('params', {}))
            json.dumps(result, allow_nan=False)
            self._check_run_result(operation['verb'], result)
        except Exception as error:
            # Reload: the operation may have published useful partial outputs.
            queue = self._work_queue()
            if queue.snapshot()['tasks'][id]['status'] == 'running':
                queue.fail(id, str(error))
            raise
        queue = self._work_queue()
        try:
            queue.complete(id)
            status = 'completed'
        except ValueError as error:
            # Successful effects are never repeated merely to fill an output.
            current = queue.snapshot()['tasks'][id]
            if current['status'] == 'running':
                status = 'awaiting_outputs'
            else:
                if current['status'] != 'failed':
                    queue.claim(id)
                    queue.fail(id, 'operation completed after its inputs changed; review before retry: ' + str(error))
                status = 'needs_review'
        return {'id': id, 'status': status, 'result': result, 'queue': queue.summary()}

    def record_frontier(self, *, summary=True, output=None, **options):
        from .record_candidates import record_frontier
        if type(summary) is not bool:
            raise ValueError('summary must be boolean')
        previous = options.get('previous')
        if isinstance(previous, str):
            source = Path(previous)
            options['previous'] = json.loads((source if source.is_absolute() else self.root / source).read_text())
        result = record_frontier(**options)
        if output is None:
            output = f'evidence/record-frontier-{time.monotonic_ns()}.json'
        path = self._retain_analysis('record_frontier', result, output)
        if not summary:
            return {**result, 'path': path}
        return _record_frontier_summary(result) | {'path': path}

    def record_rows(self, *, summary=False, output=None, **options):
        from .record_candidates import read_record_rows
        if type(summary) is not bool:
            raise ValueError('summary must be boolean')
        result = read_record_rows(**options)
        path = self._retain_analysis('record_rows', result, output)
        if summary:
            rows = result['rows']
            named = [row for row in rows if row.get('name')]

            def preview(row, *, raw=False):
                item = {key: row[key] for key in ('index', 'offset')}
                if row.get('name') is not None:
                    item.update(name=row['name'][:80], name_truncated=len(row['name']) > 80)
                if raw:
                    item.update(raw_prefix_hex=row['raw_hex'][:64],
                                raw_prefix_truncated=len(row['raw_hex']) > 64)
                return item

            reply = {key: result[key] for key in ('source', 'stride', 'record_count',
                                                 'start', 'next_row', 'complete', 'claim')}
            reply.update(format='fdisbull-record-rows-summary-1', returned_rows=len(rows),
                         named_rows_in_returned_range=len(named),
                         named_rows=[preview(row) for row in named[:16]],
                         named_rows_truncated=len(named) > 16,
                         example_rows=[preview(row, raw=True) for row in rows[:4]],
                         trailing_offset=result['trailing_offset'],
                         trailing_bytes=len(result['trailing_hex']) // 2)
        else:
            reply = result
        return reply | {'path': path} if path is not None else reply

    def sample_contexts(self, **options):
        self._controller._require_available('sample-contexts')
        backend = self._session_backend()
        if backend in ('rust-dos', 'qemu-dos'):
            if backend == 'qemu-dos':
                from .z_qemu_samples import sample_contexts
            else:
                from .z_rust_samples import sample_contexts
            result = sample_contexts(self.d, **options)
            # Recipes, queue workers and Python wrappers must not treat
            # a retained stop as permission to run their next step.
            if self._controller._active_actions is not None and result['status'] != 'sampled':
                raise SamplingInterrupted(result)
            return result
        from .z_dos import sample_execution_contexts
        return sample_execution_contexts(self.d, **options)


class ZController:
    """Own one dedicated project and debugger until close or stream termination.

    A failed action can leave intentional or partial guest/state changes. The next
    request retains that context for inspection and recovery. Sibling Python
    imports follow normal Python caching; the selected action file itself is
    compiled from its current bytes on every action/list request, without pycache.
    """

    def __init__(self, project, session, actions_path, *, root=None):
        self.actions_path = Path(actions_path).expanduser().resolve()
        self.ctx = ZContext(self, project, session,
                            Path(root).expanduser().resolve() if root is not None
                            else self.actions_path.parent)
        self.closed = False
        self.started_ns = time.monotonic_ns()
        self._module_name = '_fdisbull_z_actions_' + uuid.uuid4().hex
        self._active_actions = None
        self._depth = 0
        self._lock = threading.Lock()
        self.recipes_path = self.actions_path.with_suffix('.z.json')
        self._recipe_progress = []
        self._capture_progress = None

    @classmethod
    def open(cls, project_path, executable, game_dir, actions_path, *, root=None,
             debugger_options=None, project_factory=None):
        if project_factory is None:
            from .project import Project
            project_factory = Project
        project = project_factory(project_path)
        try:
            from .dos_default import DEFAULT_DOS_BACKEND
            options = debugger_options or {}
            if (options.get('backend') is None and DEFAULT_DOS_BACKEND == 'qemu-dos'
                    and project.meta['format'] in ('COM', 'MZ')):
                from .z_qemu import native_defaults
                # Keep the backend omitted for the debugger's native input checks.
                options = native_defaults(options)
            session = project.debugger(executable, game_dir, **options)
            try:
                return cls(project, session, actions_path, root=root)
            except BaseException:
                session.close()
                raise
        except BaseException:
            project.__exit__(*sys.exc_info())
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _builtins(self):
        if self.ctx._session_backend() != 'qemu-dos':
            return BUILTINS
        from .z_qemu_mouse import available
        result = {**BUILTINS, 'session-release': (
            'After an interruption specify the key and modifiers or the held mouse button. '
            'Queue only owed releases and run separately.')}
        if available(self.ctx.d):
            result['session-raster'] = 'Start, advance, observe or stop a VGA source stream. Advance runs the guest.'
        return result

    def _unavailable_builtins(self):
        if self.ctx._session_backend() == 'qemu-dos':
            from .z_qemu import unavailable
            return unavailable(self.ctx.d)
        if self.ctx._session_backend() == 'rust-dos':
            from .z_rust_samples import can_sample
            from .z_rust_call import can_call
            from .z_rust_near import supported
            disabled = frozenset() if supported(self.ctx.d) else _NEAR_CALLS
            if not can_call(self.ctx.d):
                disabled |= {'call'}
            if not callable(getattr(self.ctx.d, '_serializer_reader', None)):
                disabled |= _SAVE_INSPECTORS
            if not can_sample(self.ctx.d):
                disabled |= {'sample-contexts'}
            return disabled
        return frozenset()

    def _unavailable_reason(self, verb):
        if self.ctx._session_backend() == 'qemu-dos':
            if verb in ('session-save', 'session-restore'):
                return f'{verb} needs --qemu-checkpoint-tool and the full DOS checkpoint extension'
            return f'{verb} is unavailable on this QEMU DOS session'
        if verb in _SAVE_INSPECTORS:
            return f'{verb} needs a paused RAM reader on Rust-DOS'
        if verb == 'sample-contexts':
            return 'sample-contexts needs --deterministic or an ordinary_sample_v1 native Rust-DOS session'
        if verb in _NEAR_CALLS:
            return f'{verb} requires a Rust-DOS guest with the negotiated near_frame_v1 extension'
        return f'{verb} is unavailable on this Rust-DOS session'

    def _require_available(self, verb):
        spec = (self._active_actions or {}).get(verb)
        if spec and spec.get('unavailable'):
            raise ValueError(f"{verb} is unavailable. {spec['unavailable']}")
        if verb in self._unavailable_builtins():
            raise ValueError(self._unavailable_reason(verb))

    def _validate_session_step(self, step, *, actions=None):
        verb, params = step['verb'], step.get('params', {})
        if self.ctx._session_backend() == 'qemu-dos' and verb in ('session-release', 'session-raster'):
            raise ValueError(f'{verb} requires an explicit controller request')
        if self.ctx._session_backend() == 'qemu-dos' and verb == 'call':
            from .z_qemu import check_read
            check_read(**params)
            return
        if self.ctx._session_backend() == 'rust-dos' and (verb == 'call' or verb in _NEAR_CALLS):
            from .z_rust_requests import validate
            validate(verb, params, self.ctx.root, session=self.ctx.d)
            if verb == 'capture-native-call' and params.get('trigger') is not None:
                trigger = params['trigger']
                from .z_rust_requests import bind_trigger
                self._require_available(trigger['verb'])
                bind_trigger(self.ctx, trigger, self._active_actions if actions is None else actions)
                self._validate_session_step(trigger, actions=actions)
            return
        if verb in _SAVE_INSPECTORS and self.ctx._session_backend() == 'rust-dos':
            _check_save_request(verb, params, self.ctx.root)
            return
        if verb == 'sample-contexts' and self.ctx._session_backend() == 'qemu-dos':
            from .z_dos import check_sample_options
            check_sample_options(**params)
            return
        if verb == 'sample-contexts' and self.ctx._session_backend() == 'rust-dos':
            from .z_rust_samples import check_options
            check_options(**params)
            return
        if verb == 'run':
            self.ctx._check_run(**params)
            return
        if verb == 'frame':
            self.ctx._check_frame(**params)
            return
        if verb == 'expect-frame':
            self.ctx._check_expectation(**params)
            return
        if verb not in _SESSION_VERBS:
            return
        operation = getattr(self.ctx, verb.replace('-', '_'))
        inspect.signature(operation).bind(**params)
        if verb == 'session-press':
            self.ctx._check_press(**params)
        elif verb == 'session-click':
            self.ctx._check_click(**params)
        elif verb in ('session-save', 'session-restore'):
            self.ctx._check_slot(**params)

    def _recipe_steps(self, steps, queue_state):
        """Include queued work that can be identified before this request."""
        for step in steps:
            yield step
            if step['verb'] != 'run-work':
                continue
            if 'tasks' not in queue_state:
                queue = self.ctx._work_queue()
                queue_state['tasks'] = queue.snapshot()['tasks']
                queue_state['tasks'].pop(queue_state.get('claimed'), None)
                queue_state['ready'] = iter(item['id'] for item in queue.ready())
            tasks = queue_state['tasks']
            task_id = step.get('params', {}).get('id')
            if task_id is None:
                task_id = next((key for key in queue_state['ready'] if key in tasks), None)
            elif not isinstance(task_id, str):
                raise ValueError('Expected a queued task name')
            task = tasks.pop(task_id, None)
            if task and task.get('operation'):
                yield task['operation']

    def _check_session_plan(self, steps, *, claimed=None):
        """Check known slot use before input, without executing or claiming any step."""
        slots = set(self.ctx._session_slots)
        queue_state = {'claimed': claimed}
        plan = None
        if self.ctx._session_backend() == 'rust-dos':
            from .z_rust_requests import Plan
            plan = Plan(self.ctx)
        elif self.ctx._session_backend() == 'qemu-dos':
            from .z_qemu import Plan
            plan = Plan(self.ctx)

        def check(sequence, path):
            for step in self._recipe_steps(sequence, queue_state):
                verb, params = step['verb'], step.get('params', {})
                self._require_available(verb)
                self._validate_session_step(step)
                if plan is not None:
                    if verb == 'capture-native-call' and params.get('trigger') is not None:
                        check([params['trigger']], path)
                    plan.admit(verb, params)
                if verb == 'session-save':
                    if params['slot'] in slots and not params.get('replace'):
                        raise ValueError('Checkpoint slot already exists. Use replace=true to replace it')
                    slots.add(params['slot'])
                elif verb == 'session-restore' and params['slot'] not in slots:
                    raise ValueError('Unknown checkpoint slot in this controller')
                nested = (self._active_actions or {}).get(verb, {}).get('capture')
                if nested:
                    if verb in path or len(path) + self._depth >= 32:
                        raise ValueError('composed action depth exceeds 32')
                    check(nested['steps'], (*path, verb))

        check(steps, ())

    def _load_actions(self):
        source = self.actions_path.read_bytes()
        code = compile(source, str(self.actions_path), 'exec', dont_inherit=True)
        module = ModuleType(self._module_name)
        module.__file__ = str(self.actions_path)
        sys.modules[self._module_name] = module
        exec(code, module.__dict__)
        declared = getattr(module, 'ACTIONS', None)
        if not isinstance(declared, dict):
            raise ValueError('trusted action module must export an ACTIONS object')
        actions = {}
        for name, spec in declared.items():
            if not isinstance(name, str) or not name.strip() or name in self._builtins():
                raise ValueError(f'invalid or reserved action name: {name!r}')
            if not isinstance(spec, dict) or not callable(spec.get('handler')):
                raise ValueError(f'action {name!r} needs a callable handler')
            metadata = {key: spec.get(key, '') for key in ('description', 'entry', 'next_state')}
            if any(not isinstance(value, str) for value in metadata.values()):
                raise ValueError(f'action {name!r} metadata must be strings')
            actions[name] = {'handler': spec['handler'], **metadata,
                             'parameters': _parameter_contract(spec['handler'], skip_first=True)}
        from .z_capture import read_recipes, recipe_handler, validate_recipe
        for name, recipe in read_recipes(self.recipes_path).items():
            validated = validate_recipe(name, reserved=self._builtins(), **recipe)
            if name in actions:
                # Promoting a recipe to a target-specific Python operation retains
                # its input fallback on disk without shadowing the new handler.
                continue
            actions[name] = {'handler': recipe_handler(name, validated),
                             'description': 'Captured input/operation recipe',
                             'entry': recipe['entry'], 'next_state': recipe['next_state'],
                             'capture': recipe}
        # A stored recipe can predate the choice of backend. Check its
        # transitive dependencies before any earlier step can send input.
        pending = [(verb, self._unavailable_reason(verb)) for verb in self._unavailable_builtins()]
        parents = {}
        for name, spec in actions.items():
            if 'capture' in spec:
                for step in self._recipe_steps(spec['capture']['steps'], {}):
                    parents.setdefault(step['verb'], set()).add(name)
                    try:
                        self._validate_session_step(step, actions=actions)
                    except (ValueError, TypeError) as error:
                        spec['unavailable'] = str(error)
                        pending.append((name, str(error)))
        while pending:
            dependency, reason = pending.pop()
            for name in parents.pop(dependency, ()):
                if not actions[name].get('unavailable'):
                    actions[name]['unavailable'] = reason
                    pending.append((name, reason))
        return actions

    def _builtin_parameters(self):
        from .serializer_discovery import discover_serializer_calls
        from .serializer_candidates import extract_serializer_candidates
        from .record_candidates import record_frontier, read_record_rows
        from .z_native import invoke_native
        from .z_dos import sample_execution_contexts
        from .z_call_contract import capture_native_call, invoke_captured_call
        from .z_capture_watch import native_capture_watch
        handlers = {'call': self.ctx.call, 'run': self.ctx.run, 'frame': self.ctx.frame,
                    'expect-frame': self.ctx.expect_frame,
                    'capture-action': self._capture_action, 'observe-state': self.ctx.observe_state,
                    'serializer-discovery': discover_serializer_calls,
                    'serializer-candidates': extract_serializer_candidates,
                    'invoke-native': invoke_native, 'record-frontier': record_frontier,
                    'record-rows': read_record_rows, 'sample-contexts': sample_execution_contexts,
                    'capture-native-call': capture_native_call, 'invoke-captured-call': invoke_captured_call,
                    'work-queue': self.ctx.work_queue, 'run-work': self.ctx.run_work,
                    'native-capture-watch': native_capture_watch, 'operation-goal': self.ctx.operation_goal}
        if self.ctx._session_backend() == 'rust-dos':
            from .z_rust_samples import sample_contexts
            handlers['sample-contexts'] = sample_contexts
        handlers.update({name: getattr(self.ctx, name.replace('-', '_')) for name in _SESSION_VERBS})
        if self.ctx._session_backend() == 'qemu-dos':
            from .z_qemu import release
            from .z_qemu_samples import sample_contexts
            handlers['sample-contexts'] = sample_contexts
            handlers['session-release'] = release
            if 'session-raster' in self._builtins():
                from .z_qemu_mouse import raster
                handlers['session-raster'] = raster
        result = {name: _parameter_contract(handler, skip=('ctx', 'read_bytes', 'session'))
                  for name, handler in handlers.items()}
        for verb in ('serializer-discovery', 'serializer-candidates', 'record-frontier'):
            result[verb]['optional'].update(_parameter_contract(getattr(self.ctx, verb.replace('-', '_')))['optional'])
        for verb, handler in (('serializer-candidates', self._serializer_candidates_reply),
                              ('record-rows', self._record_rows_reply),
                              ('record-frontier', self.ctx.record_frontier)):
            result[verb]['optional'].update(_parameter_contract(handler)['optional'])
            result[verb]['generated_defaults'] = {'output': f'evidence/{verb}-{{monotonic_ns}}.json'}
        result.update({name: {'required': [], 'optional': {}} for name in ('list', 'close')})
        for verb in ('capture-native-call', 'invoke-captured-call'):
            wrapper = _parameter_contract(getattr(self.ctx, verb.replace('-', '_')))
            result[verb]['optional'].update(wrapper['optional'])
            result[verb]['required'] = wrapper['required']
        from .z_queue import DependencyQueue
        result['work-queue']['operations'] = {op: _parameter_contract(getattr(DependencyQueue, method), skip_first=True)
            for op, method in {'add': 'add_task', 'publish': 'publish', 'claim': 'claim',
                               'complete': 'complete', 'fail': 'fail', 'retry': 'retry'}.items()}
        return result

    def _serializer_candidates_reply(self, *, summary=True, output=None, **options):
        if output is None:
            output = f'evidence/serializer-candidates-{time.monotonic_ns()}.json'
        return self.ctx.serializer_candidates(summary=summary, output=output, **options)

    def _record_rows_reply(self, *, summary=True, output=None, **options):
        if output is None:
            output = f'evidence/record-rows-{time.monotonic_ns()}.json'
        return self.ctx.record_rows(summary=summary, output=output, **options)

    def _invoke(self, verb, params):
        if self._active_actions is None:
            raise RuntimeError('ctx.invoke is available inside a loaded action request')
        self._require_available(verb)
        if verb in _SESSION_VERBS or verb in ('call', 'run', 'frame', 'expect-frame'):
            return getattr(self.ctx, verb.replace('-', '_'))(**params)
        if verb in ('serializer-candidates', 'record-rows'):
            return getattr(self, '_' + verb.replace('-', '_') + '_reply')(**params)
        if verb in ('serializer-discovery', 'invoke-native', 'record-frontier', 'sample-contexts',
                    'capture-native-call', 'invoke-captured-call', 'work-queue', 'run-work',
                    'native-capture-watch', 'operation-goal'):
            return getattr(self.ctx, verb.replace('-', '_'))(**params)
        if verb not in self._active_actions:
            raise ValueError(f'unknown action: {verb!r}')
        if self._depth >= 32:
            raise ValueError('composed action depth exceeds 32')
        if 'capture' in self._active_actions[verb]:
            self._check_session_plan([{'verb': verb}])
        self._depth += 1
        try:
            return self._active_actions[verb]['handler'](self.ctx, **params)
        finally:
            self._depth -= 1

    def _capture_action(self, *, name, steps, entry='', next_state='', observation=None,
                        requires=None, execute=False, replace=False):
        from .z_capture import save_recipe, validate_recipe, recipe_handler
        if type(execute) is not bool or type(replace) is not bool:
            raise ValueError('execute and replace must be boolean')
        recipe = validate_recipe(name, steps, reserved=self._builtins(), entry=entry,
                                 next_state=next_state, observation=observation, requires=requires)
        for step in self._recipe_steps(recipe['steps'], {}):
            self._require_available(step['verb'])
            self._validate_session_step(step)
        if execute:
            self._check_session_plan(recipe['steps'])
        for step in recipe['steps']:
            if step['verb'] in _SESSION_VERBS:
                continue
            if step['verb'] not in self._active_actions and step['verb'] not in (
                    'call', 'run', 'frame', 'expect-frame', 'serializer-candidates', 'serializer-discovery',
                    'invoke-native', 'record-frontier', 'record-rows', 'sample-contexts',
                    'capture-native-call', 'invoke-captured-call', 'work-queue', 'run-work',
                    'native-capture-watch', 'operation-goal'):
                raise ValueError(f'capture references unknown verb: {step["verb"]!r}')
        if name in self._active_actions and 'capture' not in self._active_actions[name]:
            raise ValueError('an authored Python action already uses that name')
        save_recipe(self.recipes_path, name, recipe, replace=replace)
        self._active_actions[name] = {'handler': recipe_handler(name, recipe),
                                      'description': 'Captured input/operation recipe',
                                      'entry': entry, 'next_state': next_state, 'capture': recipe}
        result = {'name': name, 'path': str(self.recipes_path), 'recipe': recipe,
                  'status': 'captured; observation is an authored claim'}
        self._capture_progress = result
        if execute:
            # Capture before invoking so an interruption still leaves a reusable
            # recipe; never replay automatically after a partial failure.
            result['before'] = self.ctx.frame(output=f'evidence/capture-before-{time.monotonic_ns()}.png')
            result['execution'] = self._invoke(name, {})
            result['after'] = self.ctx.frame(output=f'evidence/capture-after-{time.monotonic_ns()}.png')
        return result

    def _dispatch(self, verb, params):
        if verb == 'close':
            if params:
                raise ValueError('close takes no params')
            self.close()
            return {'closed': True}
        if self.closed or getattr(self.ctx.d, 'closed', False):
            raise RuntimeError('controller debugger is closed')
        self._require_available(verb)
        if verb == 'session-release' and self.ctx._session_backend() == 'qemu-dos':
            from .z_qemu import release
            return release(self.ctx, **params)
        if verb == 'session-raster' and verb in self._builtins():
            from .z_qemu_mouse import raster
            return raster(self.ctx.d, **params)
        if verb in _SESSION_VERBS or verb in ('call', 'run', 'frame', 'expect-frame'):
            return getattr(self.ctx, verb.replace('-', '_'))(**params)
        if verb in ('serializer-candidates', 'record-rows'):
            return getattr(self, '_' + verb.replace('-', '_') + '_reply')(**params)
        if verb in ('serializer-discovery', 'invoke-native', 'record-frontier', 'sample-contexts',
                    'invoke-captured-call', 'work-queue', 'native-capture-watch', 'operation-goal'):
            return getattr(self.ctx, verb.replace('-', '_'))(**params)
        if verb == 'observe-state':
            return self.ctx.observe_state(**params)
        with _action_import_path(self.actions_path.parent):
            try:
                self._active_actions = self._load_actions()
                if verb == 'list':
                    if params:
                        raise ValueError('list takes no params')
                    disabled = self._unavailable_builtins()
                    listing = {
                        'actions': [dict(name=name, **{k: v for k, v in spec.items() if k != 'handler'})
                                    for name, spec in self._active_actions.items() if not spec.get('unavailable')],
                        'builtins': {k: v for k, v in self._builtins().items() if k not in disabled},
                        'builtin_parameters': {k: v for k, v in self._builtin_parameters().items() if k not in disabled},
                        'metadata_is_descriptive': True,
                    }
                    if self.ctx._session_backend() == 'qemu-dos':
                        from .z_qemu import describe
                        describe(listing)
                    if self.ctx._session_backend() == 'rust-dos':
                        from .z_rust_requests import describe
                        describe(listing, self.ctx.d)
                        for name in _SAVE_INSPECTORS - disabled:
                            listing['builtins'][name] += (
                                '. Read paused linear32 RAM as x86-32 data. Verify any candidates separately.')
                    if self.ctx._session_backend() == 'rust-dos' and 'sample-contexts' not in disabled:
                        clock = ('absolute guest millisecond boundaries' if self.ctx.d.deterministic
                                 else 'relative guest intervals at ordinary batch boundaries')
                        listing['builtins']['sample-contexts'] = (
                            f'Observe paused registers from program_start at {clock}. '
                            'Existing and intervening stops end sampling. Optional linear_bytes reads up to 64 '
                            'bytes at the numeric IP as an unqualified linear address.')
                    if disabled or any(spec.get('unavailable') for spec in self._active_actions.values()):
                        listing['unavailable_builtins'] = sorted(disabled)
                        listing['unavailable_actions'] = sorted(k for k, v in self._active_actions.items()
                                                                if v.get('unavailable'))
                        listing['unavailable_reasons'] = {k: v['unavailable'] for k, v in self._active_actions.items()
                                                          if v.get('unavailable')}
                    return listing
                if verb == 'capture-action':
                    return self._capture_action(**params)
                return self._invoke(verb, params)
            finally:
                self._active_actions = None
                sys.modules.pop(self._module_name, None)

    def handle(self, request):
        """Return one JSON-compatible response; request/action errors keep the guest."""
        with self._lock:
            started = time.monotonic_ns()
            self.ctx.request_started_ns = started
            self._recipe_progress = []
            self._capture_progress = None
            response = {'id': None, 'verb': None}
            try:
                if not isinstance(request, dict):
                    raise ValueError('request must be an object')
                json.dumps(request, allow_nan=False)
                response.update(id=request.get('id'), verb=request.get('verb'))
                if set(request) - {'id', 'verb', 'params'}:
                    raise ValueError('request accepts only id, verb and params')
                verb, params = request.get('verb'), request.get('params', {})
                if not isinstance(verb, str) or not verb:
                    raise ValueError('verb must be a nonempty string')
                if not isinstance(params, dict):
                    raise ValueError('params must be an object')
                result = self._dispatch(verb, params)
                json.dumps(result, allow_nan=False)
                response.update(ok=True, result=result)
            except (Exception, SystemExit) as error:
                response.update(ok=False, error={'type': type(error).__name__, 'message': str(error)},
                                effects='not rolled back; inspect current state before retrying')
                if isinstance(error, FrameExpectationError):
                    response['frame_expectation'] = error.diagnostic
                if isinstance(error, SamplingInterrupted):
                    response['samples'] = error.samples
                if isinstance(error, SessionClickError):
                    response['unconfirmed_click'] = error.target
                if isinstance(error, RunInterrupted):
                    response['interrupted_run'] = error.result
                if self._recipe_progress:
                    response['recipe_progress'] = self._recipe_progress
                if self._capture_progress:
                    response['capture_progress'] = self._capture_progress
            ended = time.monotonic_ns()
            response['timing'] = {'start_monotonic_ns': started, 'end_monotonic_ns': ended,
                                  'elapsed_ms': round((ended - started) / 1000000, 3)}
            return response

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.ctx.d.close()
        finally:
            self._active_actions = None
            sys.modules.pop(self._module_name, None)
            self.ctx.p.__exit__(None, None, None)


def _reject_constant(value):
    raise ValueError(f'non-JSON numeric constant: {value}')


def serve_controller(controller, input_stream, output_stream, *, error_stream=None):
    """Serve one response per request; keep request failures local, close on EOF.

    Diagnostics from trusted Python go to error_stream, preserving JSON stdout.
    Oversized lines are drained as one bad request so later lines still work.
    Transport failures and interrupts leave through finally and close ownership.
    """
    error_stream = error_stream if error_stream is not None else sys.stderr

    def emit(value):
        output_stream.write(json.dumps(value, allow_nan=False, separators=(',', ':')) + '\n')
        output_stream.flush()

    try:
        ready = {'event': 'ready', 'protocol': 'fdisbull-z-controller-1',
                 'actions_path': str(controller.actions_path),
                 'trust': 'explicit local action file executes arbitrary trusted Python',
                 'controller_started_monotonic_ns': controller.started_ns,
                 'ready_monotonic_ns': time.monotonic_ns()}
        session = controller.ctx.d
        if controller.ctx._session_backend() == 'qemu-dos':
            ready['debugger'] = dict(backend='qemu-dos', run=session.run_id,
                                     runtime_profile=session.metadata['runtime_profile'],
                                     clock=session.vm.machine_configuration['clock_profile']['profile'])
        if getattr(session, 'backend_name', None) == 'rust-dos':
            ready['debugger'] = dict(backend='rust-dos', run=session.run_id,
                                     real_mode=session.real_mode, deterministic=session.deterministic,
                                     native_extensions=session.native_extensions,
                                     runtime_profile=session.metadata['runtime_profile'],
                                     emulator_sha256=session.metadata['emulator_sha256'],
                                     native_features=session.metadata.get('native_features', []))
            if 'requested_sdl_video_driver' in session.metadata:
                ready['debugger']['requested_sdl_video_driver'] = session.metadata['requested_sdl_video_driver']
        emit(ready)
        while not controller.closed:
            line = input_stream.readline(MAX_REQUEST_BYTES + 1)
            if not line:
                return 0
            try:
                encoded = line if isinstance(line, bytes) else line.encode('utf-8')
                if len(encoded) > MAX_REQUEST_BYTES:
                    newline = b'\n' if isinstance(line, bytes) else '\n'
                    while line and not line.endswith(newline):
                        line = input_stream.readline(MAX_REQUEST_BYTES + 1)
                    raise ValueError('request exceeds 1 MiB')
                request = json.loads(encoded, parse_constant=_reject_constant)
            except (ValueError, UnicodeError, RecursionError) as error:
                emit({'id': None, 'ok': False,
                      'error': {'type': 'InvalidJSON', 'message': str(error)}})
                continue
            with redirect_stdout(error_stream):
                response = controller.handle(request)
            emit(response)
        return 0
    finally:
        with redirect_stdout(error_stream):
            controller.close()


def serve(project_path, executable, game_dir, actions_path, *, root=None,
          debugger_options=None, input_stream=None, output_stream=None,
          error_stream=None, project_factory=None):
    """CLI seam: open one owner, run JSONL, and close it on every exit path."""
    input_stream = input_stream if input_stream is not None else sys.stdin
    output_stream = output_stream if output_stream is not None else sys.stdout
    error_stream = error_stream if error_stream is not None else sys.stderr
    started = time.monotonic_ns()
    with redirect_stdout(error_stream):
        controller = ZController.open(project_path, executable, game_dir, actions_path,
                                      root=root, debugger_options=debugger_options,
                                      project_factory=project_factory)
    controller.started_ns = started
    return serve_controller(controller, input_stream, output_stream, error_stream=error_stream)
