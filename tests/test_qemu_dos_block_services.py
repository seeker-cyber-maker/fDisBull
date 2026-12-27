"""Offline contract for the opt-in DOS score and text service."""
import struct

import pytest

from fdisbull import dos_block_services as blocks
from fdisbull.common_uil import digest
from fdisbull.project import Project
from support.dos_block_fixture import choices, score_package


def handoff():
    return dict(region=7, sequence=1, inputs=[7, 5])


def test_installed_example_and_discovery_preserve_the_qualification_boundary():
    from importlib.resources import files
    import json
    from pathlib import Path
    from fdisbull.cli import METHODS
    from fdisbull.dos_migration import migration_status

    root = files('fdisbull')
    assert json.loads(root.joinpath('data/dos-score-service.json').read_text()) == score_package()
    assert "db 'FDBUIL1',0" in root.joinpath('dos_guest/score_service.asm').read_text()
    assert 'debug-block-service' in METHODS
    report = migration_status(surface='udl-uil-block-services')
    row, = report['extra_surfaces']
    assert row['status'] == 'partial' and row['qualification'] == 'unqualified'
    assert 'debug-block-service' in row['native_route'] and not report['default_switch_gate']['eligible']
    plan = json.loads((Path(__file__).resolve().parents[1] / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    section, = [g for g in plan['work_groups'] if row['id'] in g['surface_ids']]
    assert section['qualification'] == 'unqualified'
    for suffix in ('lab', 'host', 'native'):
        assert 'block-services-' + suffix in section['existing_test_sets']


@pytest.fixture
def project(tmp_path):
    program = tmp_path / 'SCORE.COM'
    program.write_bytes(b'\x90' + blocks.REQUEST.pack(blocks.MAGIC, 0x100, 0, 0, 0, 0) + bytes(86))
    with Project.create(tmp_path / 'score.fdb', program, image='com') as db:
        yield db


@pytest.fixture
def entries(project):
    return choices(project.store_uil_package('score', score_package())['id'])


def test_descriptor_only_admits_complete_empty_trailer_in_com(project):
    data = project.regions(1)[0].data
    assert blocks.descriptor(data) == 0x100 and blocks.profile(data)['requires_stopped_com']
    assert blocks.SIZE == 106 == len(data) - 1
    for invalid in (b'', data[:-1], data + b'\0', data[:-1] + b'1', bytes(65536),
                    data[:9] + struct.pack('<H', 0x101) + data[11:],
                    data[:9] + struct.pack('<H', 0xff) + data[11:]):
        assert blocks.descriptor(invalid) is None and blocks.profile(invalid) is None


@pytest.mark.parametrize('mask, selected', [(1, 'original'), (2, 'uil'), (3, 'uil')])
def test_mask_and_priority_are_independent_of_order(project, entries, mask, selected):
    forward = blocks.selection(project, 1, entries, mask)
    assert forward == blocks.selection(project, 1, entries[::-1], mask)
    entries[1].clear()
    assert forward[7]['implementation'] == selected


@pytest.mark.parametrize('bad', [0, -1, True, '1', 1.0, 65536, 4, None])
def test_invalid_or_empty_selection_does_not_implicitly_choose_original(project, entries, bad):
    with pytest.raises(ValueError):
        blocks.selection(project, 1, entries, bad)


@pytest.mark.parametrize('change', [
    dict(mask=True), dict(mask=0), dict(priority=3), dict(priority=-1), dict(region=0),
    dict(region='7'), dict(other=4), dict(implementation='bad'), dict(package=None),
    dict(package='uil:' + 'a' * 64), dict(implementation='original')])
def test_bad_region_declaration_fails_before_installation(project, entries, change):
    entries[1].update(change)
    with pytest.raises(ValueError):
        blocks.selection(project, 1, entries, 3)


def test_masked_code_still_needs_a_valid_linked_version(project, entries):
    with pytest.raises(ValueError):
        blocks.selection(project, 2, entries, 1)
    project.db.execute("UPDATE common_uil_packages SET sha256=?", ('0' * 64,))
    project.db.commit()
    with pytest.raises(ValueError):
        blocks.selection(project, 1, entries, 1)


def test_original_runs_only_in_guest_and_can_be_cancelled(project, entries):
    ticket = blocks.propose(project, 1, handoff(), entries[0])
    assert ticket.report()['state'] == 'ready' and not ticket.events
    assert ticket.response(False) == ('original', struct.pack('<H', 1) + bytes(84))
    assert ticket.response(True) == ('cancelled', struct.pack('<H', 3) + bytes(84))


def test_pure_selection_returns_one_wrapped_score_without_text(project):
    item = project.store_uil_package('plain', score_package([]))
    ticket = blocks.propose(project, 1, dict(handoff(), inputs=[65535, 2]), choices(item['id'])[1])
    assert ticket.report()['state'] == 'ready'
    assert blocks.REPLY.unpack(ticket.response(False)[1]) == (2, 65534, 0, bytes(80))


def test_reverse_notification_selective_join_partial_refusal_and_exact_one_reply(project, entries):
    ticket = blocks.propose(project, 1, handoff(), entries[1])
    report = ticket.report()
    assert report['state'] == 'pending_host'
    first, second = report['remaining']
    assert all(e['sha256'] == digest(e['event']) for e in report['notifications'])
    report['notifications'][1]['event']['resource']['text'] = 'changed'
    report['selected'].clear()
    assert not ticket.notify(second)['duplicate']
    assert ticket.notify(second)['duplicate']
    assert ticket.join([second, first]) == dict(joined=False, missing=[first])
    assert not ticket.joined
    assert ticket.join([second])['joined'] and ticket.report()['remaining'] == [first]
    with pytest.raises(ValueError, match='Join'):
        ticket.response(False)
    ticket.notify(first)
    with pytest.raises(ValueError, match='Join'):
        ticket.response(False)
    assert ticket.join([first])['joined'] and ticket.report()['state'] == 'ready'
    assert ticket.response(False) == ('uil', blocks.REPLY.pack(2, 35, 13, b'Score updated'))
    assert ticket.response(True) == ('cancelled', blocks.REPLY.pack(3, 0, 0, b''))


def test_foreign_and_duplicate_join_members_do_not_advance_a_ticket(project, entries):
    ticket = blocks.propose(project, 1, handoff(), entries[1])
    other = blocks.propose(project, 1, handoff(), entries[1])
    event = ticket.events[0]['id']
    foreign = other.events[0]['id']
    ticket.notify(event)
    for values in ([], [event, event], [event, foreign], [42], None, event):
        with pytest.raises(ValueError, match='distinct'):
            ticket.join(values)
    with pytest.raises(ValueError, match='Unknown'):
        ticket.notify(foreign)
    assert not ticket.joined and set(ticket.prepared) == {event}


@pytest.mark.parametrize('lines', [('x' * 81,), ('a' * 40, 'x' * 41), ('\n',), ('\x7f',),
                                   ('\u2603',), ('x',) * 17])
def test_text_limit_is_checked_before_first_notification(project, lines):
    revision = project.store_uil_package('too much', score_package(lines))['id']
    with pytest.raises(ValueError, match='CP437|notification|printable'):
        blocks.propose(project, 1, handoff(), choices(revision)[1])


def test_no_resource_uri_or_native_service_can_be_dispatched(project):
    item = score_package(['text'])
    program = item['program']
    program['functions'][0]['body'][-1]['service'] = 'image.show'
    item['presentation']['resources'] = [dict(kind='graphic', uri='local:unopened')]
    for part in ('presentation', 'orchestration'):
        item[part]['program_sha256'] = digest(program)
    revision = project.store_uil_package('image', item)['id']
    with pytest.raises(ValueError, match='text resources'):
        blocks.selection(project, 1, choices(revision), 1)


@pytest.fixture
def machine(project, monkeypatch):
    """Use a real version, package store and lock with an explicit stopped RAM peer."""
    from hashlib import sha256
    from threading import RLock
    from types import SimpleNamespace as NS
    from fdisbull import qemu_dos_block_services as live
    from fdisbull.qemu_session_revision import SessionRevision

    body = project.regions(1)[0].data
    address = 0x20100
    vm = NS(lock=RLock(), qmp=NS(socket=object()), gdb=NS(socket=object()),
            process=NS(poll=lambda: None), session_revision=SessionRevision(),
            machine_configuration=dict(cpus=1))
    mapping = dict(runtime_base=address, static_base=project.regions(1)[0].start,
                   module_size=len(body), expected_module_sha256=sha256(body).hexdigest(),
                   source_sha256=project.meta['source_sha256'])
    process = dict(psp_segment=0x2000, source_mapping=mapping)
    session = NS(closed=False, vm=vm, project=project, session_id=vm.session_revision.session_id,
                 capabilities=dict(dos_block_services=blocks.profile(body)), version=project.version(),
                 run_id='run', _process=process, _channel=object(), _runtime_epoch='run:process:1',
                 _checkpoint_epoch=0, _runtime_admit=lambda: None,
                 _runtime_lifetime=lambda: dict(selected_projection=None))
    cpu = dict(cpu_mode='real', address_state=dict(code_bits=16, paging=False),
               registers=dict(cs='0x2000', ax='0x0000'), linear_pc=hex(address), instruction_pointer='0x100')
    log, writes = [], []
    memory = bytearray(body)
    memory[1:1 + blocks.REQUEST.size] = blocks.REQUEST.pack(blocks.MAGIC, 0x100, 7, 1, 7, 5)
    session._runtime_paused = lambda: dict(registers=cpu)
    session._runtime_domain = lambda *args: 'physical'
    session._runtime_identity = lambda domain: domain
    session._runtime_read = lambda addr, size, space: bytes(memory[addr - address:addr - address + size])
    session._runtime_recheck = lambda *args: None
    monkeypatch.setattr(live, '_ownership', lambda *args: None)

    def bind(name, base, **kw):
        assert base == address and kw['space'] == 'physical' and kw['length'] == len(body)
        assert kw['expected_hex'] == memory.hex()
        return dict(id='score')

    def write(binding, data, expected_hex, offset):
        assert binding == 'score' and offset == len(memory) - blocks.REPLY.size
        assert memory[offset:].hex() == expected_hex
        writes.append(data)
        memory[offset:] = bytes.fromhex(data)
        vm.session_revision.effect()
        return dict(verified=True, after_hex=memory[offset:].hex())

    def close():
        session.closed = True
    session.bind_runtime_memory = bind
    session.write_runtime_memory = write
    session.close = vm.close = close
    session._event = lambda name, data: log.append((name, data))
    session.request = lambda action, **kw: live.service(session, action, session_id=session.session_id, **kw)
    return NS(session=session, memory=memory, cpu=cpu, log=log, writes=writes, vm=vm)


def _pending(machine, entries, mask=1):
    call = machine.session.request
    epoch = call('configure', epoch=None, entries=entries, mask=mask)['epoch']
    result = call('begin', epoch=epoch)
    return dict(epoch=epoch, ticket=result['ticket'])


def test_one_original_request_commits_once_and_never_writes_code(machine, entries):
    call, original = machine.session.request, bytes(machine.memory)
    pending = _pending(machine, entries)
    with pytest.raises(ValueError, match='pending'):
        call('configure', epoch=pending['epoch'], entries=entries, mask=2)
    with pytest.raises(ValueError, match='pending'):
        call('begin', epoch=pending['epoch'])
    result = call('commit', **pending)
    assert result['state'] == 'committed' and result['guest_consumed'] is None
    assert result['disposition'] == 'original' and result['score'] is None
    assert bytes(machine.memory) == original[:-86] + blocks.REPLY.pack(1, 0, 0, b'')
    result['request']['inputs'][0] = 0
    assert call('status')['last']['request']['inputs'] == [7, 5]
    for action in ('commit', 'cancel', 'notify', 'join'):
        with pytest.raises(ValueError, match='consumed'):
            call(action, **pending)
    assert len(machine.writes) == 1


@pytest.mark.parametrize('changed', ['code', 'sequence', 'inputs', 'answer', 'mode', 'pc',
                                     'segment', 'registers', 'revision', 'epoch', 'checkpoint', 'package'])
def test_changed_source_state_or_epoch_rejects_before_guest_effects(machine, entries, changed):
    s = machine.session
    pending = _pending(machine, entries, 3)
    ids = s.request('status')['remaining']
    for event_id in ids:
        s.request('notify', **pending, event_id=event_id)
    s.request('join', **pending, event_ids=ids)
    if changed in ('code', 'sequence', 'inputs', 'answer'):
        machine.memory[dict(code=0, sequence=13, inputs=17, answer=-1)[changed]] ^= 1
    elif changed == 'mode':
        machine.cpu['cpu_mode'] = 'protected'
    elif changed == 'pc':
        machine.cpu['linear_pc'] = '0x20101'
    elif changed == 'segment':
        machine.cpu['registers']['cs'] = '0x2010'
    elif changed == 'registers':
        machine.cpu['registers']['ax'] = '0x0001'
    elif changed == 'epoch':
        s._runtime_epoch += '-new'
    elif changed == 'checkpoint':
        s._checkpoint_epoch += 1
    elif changed == 'package':
        s.project.db.execute('UPDATE common_uil_packages SET sha256=?', ('0' * 64,))
        s.project.db.commit()
    else:
        machine.vm.session_revision.effect()
    with pytest.raises(ValueError):
        s.request('commit', **pending)
    assert not machine.writes


def test_host_service_results_cancel_without_an_original_fallback(machine, entries):
    s = machine.session
    pending = _pending(machine, entries, 3)
    event_id = s.request('status')['remaining'][1]
    assert not s.request('notify', event_id=event_id, **pending)['duplicate']
    assert s.request('notify', event_id=event_id, **pending)['duplicate']
    call = s.request('cancel', **pending)
    assert call['state'] == 'cancelled' and call['score'] is None
    assert machine.writes == [blocks.REPLY.pack(3, 0, 0, b'').hex()]
    with pytest.raises(ValueError, match='unanswered'):
        s.request('begin', epoch=pending['epoch'])
    machine.memory[-86:] = bytes(86)
    with pytest.raises(ValueError, match='sequence'):
        s.request('begin', epoch=pending['epoch'])


@pytest.mark.parametrize('failure', ['write', 'receipt', 'log'])
def test_uncertain_response_preserves_dispatch_and_quarantines_without_replay(machine, entries, failure):
    s = machine.session
    pending = _pending(machine, entries)
    send, event = s.write_runtime_memory, s._event

    def during_dispatch(*a, **kw):
        reply = send(*a, **kw)
        if failure == 'write':
            raise TimeoutError('lost acknowledgement')
        if failure == 'receipt':
            reply['after_hex'] = 'ffff'
        return reply

    def publication(name, data):
        if name == 'dos-block-response' and failure == 'log':
            raise OSError('receipt publication failed')
        event(name, data)

    s.write_runtime_memory = during_dispatch
    s._event = publication
    with pytest.raises((ValueError, OSError)) as exc:
        s.request('commit', **pending)
    receipt = exc.value.block_service_receipt
    assert receipt['ticket'] == pending['ticket']
    assert receipt['state'] == ('committed' if failure == 'log' else 'dispatch_unknown')
    assert s.closed and machine.vm._fdisbull_control_quarantine
    assert len(machine.writes) == 1 and not s._block_services.pending


def test_changed_revision_requires_explicit_discard_without_guest_response(machine, entries):
    s = machine.session
    pending = _pending(machine, entries, 3)
    machine.vm.session_revision.effect()
    assert s.request('status')['state'] == 'stale'
    with pytest.raises(ValueError, match='Stale'):
        s.request('cancel', **pending)
    retired = s.request('discard', **pending)
    assert retired['state'] == 'discarded' and retired['guest_response_written'] is False
    with pytest.raises(ValueError, match='consumed'):
        s.request('cancel', **pending)
    new = s.request('configure', epoch=pending['epoch'], entries=entries, mask=1)
    with pytest.raises(ValueError, match='sequence'):
        s.request('begin', epoch=new['epoch'])
    assert not machine.writes


def test_failed_notification_publication_cannot_satisfy_a_join(machine, entries):
    s = machine.session
    pending = _pending(machine, entries, 3)
    event_id = s.request('status')['remaining'][0]
    event = s._event

    def failed(*_):
        raise OSError('storage unavailable')

    s._event = failed
    with pytest.raises(OSError):
        s.request('notify', event_id=event_id, **pending)
    s._event = event
    joined = s.request('join', event_ids=[event_id], **pending)
    assert not joined['joined'] and joined['missing'] == [event_id]
    assert not machine.writes


def test_endpoint_refuses_wrong_or_unmarked_session_and_caller_transaction(machine, entries):
    from fdisbull.qemu_dos_block_services import service

    s = machine.session
    for sid in (None, 'other'):
        with pytest.raises(ValueError, match='session_id'):
            service(s, 'configure', session_id=sid, epoch=None, entries=entries, mask=1)
    with s.project.transaction(True), pytest.raises(ValueError, match='transaction'):
        s.request('configure', epoch=None, entries=entries, mask=1)
    s.capabilities.clear()
    with pytest.raises(ValueError, match='descriptor'):
        s.request('status')
    assert not machine.writes and not machine.log


def test_reentrant_host_notification_and_selection_changes_fail_closed(machine, entries):
    s = machine.session
    pending = _pending(machine, entries, 3)
    event_id = s.request('status')['remaining'][0]
    captured = []

    def observer(*_):
        with pytest.raises(ValueError, match='reentrant'):
            s.request('discard', **pending)
        captured.append('refused')

    s._event = observer
    result = s.request('notify', **pending, event_id=event_id)
    assert captured == ['refused'] and result['prepared'] == [event_id]
    assert not machine.writes
