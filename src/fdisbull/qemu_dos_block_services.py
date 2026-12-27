"""Live QEMU endpoint for an explicitly cooperating, source-bound DOS COM."""
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import time
import uuid

from . import dos_block_services as blocks
from .common_uil import digest
from .operation_budget import request_deadline
from .qemu_dos_trace import _ownership
from .qemu_execution_rpc import _bound, _locked, _owner, require_live_owner


@dataclass
class _State:
    lifetime: tuple
    epoch: str | None = None
    selection_hash: str | None = None
    winners: dict = field(default_factory=dict)
    last_sequence: int = 0
    pending: blocks.Ticket | None = None
    last: dict | None = None

    def report(self):
        progress = self.pending.report() if self.pending else dict(
            state='selected' if self.epoch else 'unconfigured')
        return dict(epoch=self.epoch, selection_sha256=self.selection_hash,
                    last_sequence=self.last_sequence, last=deepcopy(self.last), **progress)


def _check(session, owner, deadline):
    if session.closed or _owner(session) != owner:
        raise ValueError('DOS block service lost the original machine')
    if time.monotonic() >= deadline:
        raise TimeoutError('DOS block service deadline expired')


def _read(session):
    """Pin the initial allocation, stopped program, complete code and request."""
    process, version = session._process, session.version['id']
    stopped = session._runtime_paused()
    registers = stopped['registers']
    state = registers['address_state']
    if (session.project.meta['format'] != 'COM' or session.vm.machine_configuration['cpus'] != 1
            or registers['cpu_mode'] != 'real' or state.get('code_bits') != 16
            or state.get('paging') is not False or session._runtime_lifetime()['selected_projection']):
        raise ValueError('DOS block services require an initial real-mode COM')
    _ownership(session, dict(capture_epoch=session._runtime_epoch))
    mapping = process['source_mapping']
    base, size = mapping['runtime_base'], mapping['module_size']
    regions = session.project.regions(version)
    if (len(regions) != 1 or regions[0].start != mapping['static_base']
            or base != process['psp_segment'] * 16 + 0x100
            or not blocks.SIZE < size <= 0xff00 or base + size > 0x100000):
        raise ValueError('DOS block source extent or PSP changed')
    source = regions[0].data[:size]
    marker = blocks.descriptor(source)
    if (marker is None or len(source) != size
            or sha256(source).hexdigest() != mapping['expected_module_sha256']
            or mapping['source_sha256'] != session.project.meta['source_sha256']):
        raise ValueError('DOS block source or cooperative descriptor mismatch')
    if (int(registers['registers']['cs'], 16) != process['psp_segment']
            or int(registers['instruction_pointer'], 16) != marker
            or int(registers['linear_pc'], 16) != base + marker - 0x100):
        raise ValueError('Stop at the declared DOS block request before calling the service')
    domain = session._runtime_domain(stopped, base, size, 'physical')
    identity = session._runtime_identity(domain)
    image = session._runtime_read(base, size, 'physical')
    session._runtime_recheck(stopped, identity, dict(address=base, length=size, space='physical'))
    # Only the region, sequence, inputs and reply are guest data. The COM
    # body, marker and declared wait address must still match the source.
    fixed = size - blocks.SIZE + len(blocks.MAGIC) + 2
    if image[:fixed] != source[:fixed]:
        raise ValueError('Live DOS block code or descriptor differs from the selected source')
    _, _, region, sequence, left, right = blocks.REQUEST.unpack_from(image, size - blocks.SIZE)
    if not region or not sequence or any(image[-blocks.REPLY.size:]):
        raise ValueError('DOS block has no unanswered guest request')
    _ownership(session, dict(capture_epoch=session._runtime_epoch))
    request = dict(region=region, sequence=sequence, inputs=[left, right], stop_offset=marker,
                   source_sha256=mapping['source_sha256'], version=version,
                   version_sha256=session.version['sha256'], capture_epoch=session._runtime_epoch,
                   revision=session.vm.session_revision.snapshot()['state_revision'],
                   registers_sha256=digest(registers['registers']), image_sha256=sha256(image).hexdigest())
    return request, base, image


def _write(session, state, action, owner, deadline):
    """Return only a typed mailbox response. The guest decides when to apply it."""
    pending = state.pending
    choice, encoded = pending.response(action == 'cancel')
    request, base, image = _read(session)
    if pending.request != request:
        raise ValueError('Stale DOS block request before dispatch')
    offset = len(image) - blocks.REPLY.size
    provenance = dict(ticket=pending.id, epoch=state.epoch, selection_sha256=state.selection_hash,
                      request=request, selected=pending.winner, disposition=choice)
    binding = session.bind_runtime_memory('block.' + pending.id, base, length=len(image),
        expected_hex=image.hex(), space='physical', provenance=provenance)
    _check(session, owner, deadline)
    record = dict(provenance, response_sha256=sha256(encoded).hexdigest(),
                  effect_owner='guest', guest_consumed=None, output_bytes=len(encoded))
    # Retire before entering the write primitive. No exception path can issue
    # the response again. The underlying RAM operation retains its own receipt.
    state.pending = None
    state.last = dict(record, state='dispatch_unknown')
    vm = session.vm
    try:
        write = session.write_runtime_memory(binding['id'], encoded.hex(),
            expected_hex=image[offset:].hex(), offset=offset)
        if write.get('verified') is not True or write.get('after_hex') != encoded.hex():
            raise ValueError('DOS block response did not verify')
        _check(session, owner, deadline)
        outcome = 'cancelled' if choice == 'cancelled' else 'committed'
        state.last = dict(record, state=outcome, delivery='readback-verified',
                          score=pending.score if choice == 'uil' else None)
        session._event('dos-block-response', deepcopy(state.last))
        _check(session, owner, deadline)
        return deepcopy(state.last)
    except BaseException as error:
        error.block_service_receipt = deepcopy(state.last)
        vm._fdisbull_control_quarantine = 'uncertain DOS block response'
        try:
            if session.vm is vm and not session.closed:
                session.close()
            elif session.vm is not vm:
                vm.close()
        except BaseException as cleanup:
            error.block_service_cleanup_error = type(cleanup).__name__
        raise


def _dispatch(session, state, action, params, owner, deadline):
    if action == 'status':
        if params:
            raise ValueError('Unexpected DOS block status parameters')
        result = state.report()
        if state.pending and state.pending.request['revision'] != session.vm.session_revision.snapshot()['state_revision']:
            result['state'] = 'stale'
        return result
    if 'epoch' not in params or params.pop('epoch') != state.epoch:
        raise ValueError('DOS block selection epoch changed')
    if action == 'configure':
        if state.pending or set(params) != {'entries', 'mask'}:
            raise ValueError('Selection needs entries, mask and no pending DOS block')
        winners = blocks.selection(session.project, session.version['id'], **params)
        epoch, selection_hash = uuid.uuid4().hex, digest(params)
        _check(session, owner, deadline)
        session._event('dos-block-selection', dict(epoch=epoch, selection_sha256=selection_hash, **params))
        _check(session, owner, deadline)
        state.winners, state.epoch, state.selection_hash = winners, epoch, selection_hash
        return state.report()
    if not state.epoch:
        raise ValueError('Configure a DOS block selection first')
    if action == 'begin':
        if params or state.pending:
            raise ValueError('A DOS block must have only one pending ticket')
        request, _, _ = _read(session)
        if request['sequence'] <= state.last_sequence:
            raise ValueError('DOS block sequence already used in this lifetime')
        winner = state.winners.get(request['region'])
        if winner is None:
            raise ValueError('No enabled implementation for the requested DOS region')
        pending = blocks.propose(session.project, session.version['id'], request, winner)
        _check(session, owner, deadline)
        session._event('dos-block-request', dict(epoch=state.epoch, **pending.report()))
        _check(session, owner, deadline)
        state.pending, state.last_sequence = pending, request['sequence']
        return state.report()
    pending = state.pending
    if pending is None or params.pop('ticket', None) != pending.id:
        raise ValueError('Missing, stale or consumed DOS block ticket')
    if action == 'discard':
        if params:
            raise ValueError('Discard accepts only a pending ticket')
        # Unlike a guest cancellation, a stale invocation can only abandon
        # its local work. Its sequence must never be issued a second time.
        record = dict(state='discarded', ticket=pending.id, sequence=pending.request['sequence'],
                      guest_response_written=False)
        session._event('dos-block-discard', dict(epoch=state.epoch, **record))
        _check(session, owner, deadline)
        state.last, state.pending = record, None
        return deepcopy(record)
    if action in ('commit', 'cancel'):
        if params:
            raise ValueError('A block response accepts only the current ticket')
        if action == 'commit' and 'package' in pending.winner:
            # Re-read the immutable binding before dispatch. Never recompute
            # an invocation as a fallback to a missing package.
            blocks.check_package(session.project, session.version['id'], pending.winner['package'])
        return _write(session, state, action, owner, deadline)
    if _read(session)[0] != pending.request:
        raise ValueError('Stale DOS block request during service preparation')
    pending = deepcopy(pending)
    if action == 'notify' and set(params) == {'event_id'}:
        update = pending.notify(**params)
    elif action == 'join' and set(params) == {'event_ids'}:
        update = pending.join(**params)
    else:
        raise ValueError('Invalid DOS block service action or arguments')
    session._event('dos-block-' + action, dict(ticket=pending.id, epoch=state.epoch, **params, **update))
    _check(session, owner, deadline)
    state.pending = pending
    return dict(state.report(), **update)


def service(session, action, *, session_id=None, **params):
    """Single live controller. Requests never follow a checkpoint into a new owner."""
    require_live_owner(session)
    if type(action) is not str or action not in blocks.ACTIONS:
        raise ValueError('Unknown DOS block service action')
    if not session.capabilities.get('dos_block_services'):
        raise ValueError('Program does not declare the cooperative DOS block descriptor')
    vm, owner = session.vm, _owner(session)
    deadline = min(request_deadline(session, 10000), _bound(session, vm))
    with _locked(session, vm, owner, deadline):
        if (session_id is not None or action != 'status') and session_id != session.session_id:
            raise ValueError('DOS block action requires the current session_id')
        if (session.project.db.in_transaction or getattr(session, '_dos_async_pending', None)
                or getattr(session, '_screenshot_hooks_running', False)):
            raise ValueError('DOS block requires an idle stopped session and no caller transaction')
        session._runtime_admit()
        if action in ('configure', 'status', 'discard'):
            session._runtime_paused()
        lifetime = owner, session._runtime_epoch
        state = getattr(session, '_block_services', None)
        if state is None or state.lifetime != lifetime:
            state = session._block_services = _State(lifetime)
        result = _dispatch(session, state, action, deepcopy(params), owner, deadline)
        _check(session, owner, deadline)
        return dict(format=blocks.FORMAT, session_id=session.session_id, epoch=state.epoch,
                    action=action, **{k: v for k, v in result.items() if k != 'epoch'})
