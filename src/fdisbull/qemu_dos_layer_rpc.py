"""Select existing DOS project layers on one stopped QEMU owner."""
from copy import deepcopy
import re

from .debug_errors import DebuggerError
from .qemu_layers import LAYER_COMMANDS


def available(session):
    process = session._process
    return (session.capabilities.get('code_layers') is True
            and LAYER_COMMANDS <= getattr(session.vm, 'qmp_commands', frozenset())
            and (process.get('source_mapping') or {}).get('live') is True
            and not process.get('v86_context')
            and not getattr(session, '_owned_machine_restored', False)
            and not getattr(session, '_dos_task_monitor', None)
            and getattr(session, '_dos_task_binding', None) is None)


def request(params):
    """Snapshot the ordered IDs before waiting for the machine lock."""
    if set(params) != {'active', 'expected_generation', 'session_id'}:
        raise ValueError('layers.configure requires session_id, expected_generation and active project IDs')
    expected, active = params['expected_generation'], params['active']
    if type(expected) is not int or not 0 <= expected < 2**63-1:
        raise ValueError('layers.configure requires a nonnegative layer generation')
    if type(active) is not list or len(active) > 64:
        raise ValueError('layers.configure requires a list of at most 64 project layers')
    active = active.copy()
    if (any(type(i) is not str or not re.fullmatch('[a-f0-9]{32}', i) for i in active)
            or len(set(active)) != len(active)):
        raise ValueError('layers.configure requires unique project layer IDs')
    return dict(params, active=active)


class _Selection:
    """Hold exactly one source selection through native dispatch and tracking."""
    def __init__(self, session, previous, active):
        self.reader = session._dos_control_reader
        self.version = session.version['id']
        self.generation = previous['generation']
        self.previous = previous['active']
        self.prior_definitions = {item['id']: item for item in previous['layers']}
        self.active = active.copy()
        self.definitions = [session.project.debug_layer_info(i) for i in active]
        for definition in previous['layers'] + self.definitions:
            if 'native_binding' in definition or definition['version'] != self.version:
                raise ValueError('layers.configure requires project source layers from the current version')
        self.receipt = None

    def check(self, session, active, definitions):
        self.reader.check()
        if (session is not self.reader.session or not available(session)
                or session.version['id'] != self.version or session._layer_generation != self.generation
                or session._layer_active != self.previous or active != self.active
                or definitions != self.definitions or self.receipt is not None):
            raise ValueError('DOS project layer selection changed before dispatch')

    def check_previous(self, session):
        # Clearing the stack still writes the old RAM. Verify the original
        # allocation and backing even when there are no incoming definitions.
        from .qemu_checkpoint_controls import _derive
        expected, ram, execute = _derive(session, self.previous, self.prior_definitions,
                                         session.run_id, session._layer_epoch())
        self.reader.check()
        if (ram != session._layer_ram_applied or execute != session._layer_exec
                or {a: expected[a] for a in ram} != session._layer_ram_base
                or {a: ram.get(a, expected[a]) for a in execute} != session._layer_exec_base):
            raise ValueError('DOS layer selection lost its original backing')

    def check_requested(self, session, expected, ram, execute):
        # Tracking also runs on initial activation. A callback may change
        # the selected allocation before the prepared transition is sent.
        from .qemu_checkpoint_controls import _derive
        by_id = {item['id']: item for item in self.definitions}
        current = _derive(session, self.active, by_id, session.run_id, session._layer_epoch())
        self.reader.check()
        if current != (expected, ram, execute):
            raise ValueError('DOS layer selection changed its requested backing')


def configure(session, params):
    """Use the existing SDK for source checks, the transition and native readback."""
    reader = session._dos_control_reader
    reader.check()
    if not available(session):
        raise ValueError('layers.configure requires a live DOS source and native project layers')
    if session.project.db.in_transaction:
        raise ValueError('layers.configure requires a separate project transaction')
    expected, active = params['expected_generation'], params['active']
    if expected != getattr(session, '_layer_generation', 0):
        raise ValueError('Stale DOS layer generation')
    previous = session.layers()
    selection = _Selection(session, previous, active)
    reader.check()
    if previous['generation'] != expected or session._layer_generation != expected:
        raise ValueError('DOS layer generation changed during admission')
    reader.layer_selection = selection
    try:
        result = session.layers(active)
        reader.check()
        state = session.layers()
        reader.check()
        if (result != selection.receipt or result['run'] != session.run_id
                or result['active_before'] != previous['active']
                or result['active'] != active or result['generation'] != expected + 1
                or result['guest_instructions_during_transition'] != 0
                or session.version['id'] != selection.version or state['active'] != active
                or state['layers'] != selection.definitions
                or state['generation'] != result['generation'] or state['native'].get('fault')):
            raise DebuggerError('DOS layer readback differs from the project transition')
        return dict(reader.vm.session_revision.snapshot(), generation=result['generation'],
                    active=active.copy(), completed=True, guest_instructions_during_transition=0,
                    native_result=deepcopy(result))
    except BaseException as error:
        # Never retry a transition after its receipt was persisted.
        if selection.receipt is None:
            raise
        if getattr(error, 'result', None) is None:
            error.result = selection.receipt
        else:
            error.layer_result = selection.receipt
        vm = reader.vm
        if vm.process.poll() is None and not (session.vm is vm and session.closed):
            vm._fdisbull_control_quarantine = 'uncertain DOS layer receipt'
            try:
                vm.close()
            except BaseException as cleanup:
                error.machine_cleanup_error = type(cleanup).__name__
        raise
    finally:
        reader.layer_selection = None
