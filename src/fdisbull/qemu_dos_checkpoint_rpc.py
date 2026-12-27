"""Local full DOS checkpoint requests. The project owns the stored bytes."""
from copy import deepcopy
import json
import re
import time

from . import qemu_dos_checkpoint as checkpoint
from .debug_errors import DebuggerError
from .external_files import _file_name
from .operation_budget import request_deadline
from .qemu_dos_control_rpc import _StoppedReader
from .qemu_execution_rpc import _bound, _locked, _owner, require_live_owner


def available(session):
    return (session.capabilities.get('save_states') is True
            and checkpoint.COMMAND in getattr(session.vm, 'qmp_commands', ())
            and not session._process.get('v86_context')
            and not getattr(session, '_owned_machine_restored', False))


def _request(session, method, params):
    if method not in ('state.save', 'state.load'):
        raise ValueError('Expected a DOS checkpoint request')
    if type(params) is not dict:
        raise ValueError('DOS checkpoint calls require an object with the current session_id')
    args = params.copy()
    requested = args.pop('session_id', None)
    if type(requested) is not str or requested != session.session_id:
        raise ValueError('DOS checkpoint requires the current session_id')
    timeout = args.pop('timeout_ms', 60000)
    deadline = request_deadline(session, timeout)
    if method == 'state.save':
        if set(args) - {'name', 'max_bytes'}:
            raise ValueError('state.save uses a project name, never an external path')
        if 'name' in args:
            _file_name(args['name'])
        if 'max_bytes' in args and (type(args['max_bytes']) is not int
                or not 1 <= args['max_bytes'] <= checkpoint.MAX_STATE):
            raise ValueError('Invalid DOS checkpoint byte budget')
    elif (set(args) - {'artifact', 'sha256'} or type(args.get('artifact')) is not str
          or not re.fullmatch('[0-9a-f]{32}', args['artifact'])
          or 'sha256' in args and (type(args['sha256']) is not str
                                  or not re.fullmatch('[0-9a-f]{64}', args['sha256']))):
        raise ValueError('state.load requires a project artifact ID and optional SHA-256')
    return requested, deadline, timeout, args


def _artifact(session, artifact):
    row = checkpoint._state_header(session, artifact)
    try:
        metadata = json.loads(row['metadata']) if row is not None else None
    except (TypeError, ValueError):
        metadata = None
    if (row is None or row['kind'] != 'state' or row['version'] != session.version['id']
            or type(metadata) is not dict or metadata.get('format') != checkpoint.checkpoint_format(session)
            or metadata.get('origin_run', row['run']) != row['run']
            or type(row['sha256']) is not str or not re.fullmatch('[0-9a-f]{64}', row['sha256'])):
        raise ValueError('Expected a full QEMU DOS process checkpoint for this project and version')
    return row


def checkpoint_rpc(session, method, params):
    requested, deadline, timeout, args = _request(session, method, params)
    require_live_owner(session)
    vm = session.vm
    owner = _owner(session)
    deadline = min(deadline, _bound(session, vm))
    with _locked(session, vm, owner, deadline):
        if requested != session.session_id or not available(session):
            raise ValueError('Full DOS process checkpoints are unavailable for this session')
        if session.project.db.in_transaction:
            raise ValueError('DOS process checkpoint requires a separate transaction')
        before = _StoppedReader(session, vm, owner, deadline)
        before.check()
        project, version, run = session.project, session.version['id'], session.run_id
        saving = method == 'state.save'
        prior_epoch = session._runtime_epoch
        if saving:
            result = session.save_state(**args)
        else:
            artifact = args['artifact']
            header = _artifact(session, artifact)
            digest, origin = header['sha256'], header['run']
            if 'sha256' in args and args['sha256'] != digest:
                raise ValueError('DOS process checkpoint differs from the requested SHA-256')
            before.check()
            result = checkpoint.load_process_state_data(
                session, None, None, source_id=artifact, expected_sha256=digest,
                admitted_header=header, timeout_ms=timeout)

        # Both operations own their native failure handling. From this point
        # the effect is complete. Never retry it if readback fails.
        current = session.vm
        cleanup_owner = vm if saving else None
        try:
            if not saving:
                if (current is vm or getattr(current, 'lock', None) is not vm.lock
                        or getattr(current, 'context', None) is not session):
                    raise DebuggerError('DOS checkpoint restore lacks an owned replacement machine')
                # From here a failed publication belongs to this replacement.
                # Even an unchanged epoch or missing stop must close it once.
                cleanup_owner = current
                if (getattr(current, '_checkpoint_restored_stopped', False) is not True
                        or vm.process.poll() is None or session.session_id == requested
                        or session._runtime_epoch == prior_epoch):
                    raise DebuggerError('DOS checkpoint restore lacks a verified replacement machine')
            if (session.project is not project or session.version['id'] != version
                    or session.run_id != run):
                raise DebuggerError('DOS checkpoint lost its project owner')
            if saving:
                before.check()
                artifact = result['artifact']
                header = _artifact(session, artifact)
                digest, origin = header['sha256'], header['run']
                if (result['kind'] != 'state' or result['run'] != run
                        or result['version'] != version or origin != run):
                    raise DebuggerError('DOS checkpoint save lost its project owner')
            else:
                if (result['source_binding_restored'] is not True or result['host_files_restored'] is not False
                        or result['capture_epoch'] != session._runtime_epoch
                        or result['origin_run'] != origin or result['checkpoint_epoch'] != session._checkpoint_epoch
                        or result['process'] != session._process or result['artifact'] != artifact):
                    raise DebuggerError('DOS checkpoint restore lacks a verified process binding')
                _StoppedReader(session, current, _owner(session), deadline).check()
            if result['sha256'] != digest:
                raise DebuggerError('DOS checkpoint receipt differs from project SHA-256')
            hint = checkpoint.disk_read_hint(current.machine_configuration,
                                             result['metadata'] if saving else result)
            reply = dict(current.session_revision.snapshot(), completed=True, storage='project-artifact',
                         artifact=artifact, sha256=digest, native_result=deepcopy(result), **hint)
            if not saving:
                reply.update(previous_session_id=requested, source_binding_restored=True,
                             host_files_restored=False, checkpoint_epoch=result['checkpoint_epoch'])
            if time.monotonic() >= min(deadline, _bound(session, current)):
                raise TimeoutError('DOS checkpoint receipt missed the original deadline')
            return reply
        except BaseException as error:
            checkpoint._retain_result(error, result)
            if cleanup_owner is not None:
                checkpoint._close_failed(session, error, cleanup_owner)
            raise
