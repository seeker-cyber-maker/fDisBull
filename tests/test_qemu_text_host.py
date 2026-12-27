"""Host-side checks for native Player admission, persistence and interrupted turns."""
from types import SimpleNamespace
import io
import json

import pytest

from fdisbull import player_checkpoints as slots, qemu_text_host as q, text_host
from fdisbull.project import Project
from test_qemu_text_game_native import _author


def config():
    return dict(format='fdisbull-text-host-1', project='one.fdb', backend='qemu-system-x86_64',
                game_dir='original', projection='revision', prepare_guest_ms=400,
                qemu_dos=dict(dos_boot_image='boot.img', dos_mcopy='mcopy',
                              qemu_firmware='firmware', qemu_checkpoint_tool='qemu-img'),
                bindings=[dict(name='attt', space='physical', source_offset=0, length=22,
                               expected_hex='eb0100', provenance='authored layout')])


def _frame_config():
    c = config()
    del c['bindings']
    c['qemu_dos']['qemu_retrace'] = 'precise'
    return c


def test_frame_host_requires_explicit_retrace_and_no_keyboard_bindings():
    c = _frame_config()
    assert text_host._config(c) == (0, 60000)
    c['bindings'] = []
    assert text_host._config(c) == (0, 60000)
    for change in ('unselected', 'other', 'mixed', 'no-prepare'):
        c = _frame_config()
        if change == 'unselected':
            del c['qemu_dos']['qemu_retrace']
        elif change == 'other':
            c['qemu_dos']['qemu_retrace'] = 'auto'
        elif change == 'mixed':
            c['bindings'] = config()['bindings']
        else:
            del c['prepare_guest_ms']
        with pytest.raises(ValueError):
            text_host._config(c)


def test_frame_host_refuses_runtime_projection_before_launch(player, monkeypatch):
    c = _frame_config()
    c.update(projection=player.manifest['projection'], game_dir=player.root)
    project = player.session.project
    monkeypatch.setattr(project, 'debugger', lambda *a, **k: pytest.fail('guest opened'))
    with pytest.raises(ValueError, match='frame projection'):
        with q.open_player(project, c, 4000):
            pytest.fail('mixed profiles accepted')


@pytest.mark.parametrize('changed', ['staged-copy', 'different-driver', 'different-buttons',
                                     'different-position', 'different-edges', 'different-pixels'])
def test_frame_witness_compares_stable_driver_state_and_checks_local_image(changed):
    sample = dict(complete=True, buttons=0, driver=dict(name='driver', sha256='one', boot_image_sha256='a'),
                  raster=dict(frame_id=1, configuration_generation=1, completed_ns=9, native_pixel_sha256='black'),
                  clock=dict(virtual_ns=10), position=[2, 3], raw_position=[2, 3], minimum=[0, 0],
                  maximum=[639, 199], button_edges={'left': 1}, driver_mickeys=[0, 0],
                  mickeys_per_eight_units=[1, 1], sensitivity_coefficients=[1, 1], position_remainders=[0, 0])
    s = SimpleNamespace(vm=SimpleNamespace(), _checkpoint_launch={'boot_image_sha256': 'a'},
                        observe_int33_mouse=lambda **kwargs: sample)
    original = q._frame_witness(s, 3000)
    sample['driver']['boot_image_sha256'] = 'b'
    with pytest.raises(ValueError, match='boot image'):
        q._frame_witness(s, 3000)
    s._checkpoint_launch['boot_image_sha256'] = 'b'
    assert q._frame_witness(s, 3000) == original
    if changed == 'different-buttons':
        sample['buttons'] = 1
        with pytest.raises(ValueError, match='released'):
            q._frame_witness(s, 3000)
        return
    if changed == 'different-driver':
        sample['driver']['sha256'] = 'two'
    elif changed == 'different-position':
        sample['raw_position'][0] += 1
    elif changed == 'different-edges':
        sample['button_edges']['left'] += 1
    elif changed == 'different-pixels':
        sample['raster']['native_pixel_sha256'] = 'white'
    assert (q._frame_witness(s, 3000) == original) is (changed == 'staged-copy')


def test_qemu_config_and_legacy_bindings_are_distinct():
    c = config()
    assert text_host._config(c) == (0, 60000)
    c['qemu_dos']['qemu_disk_read_profile'] = 'sync-pio'
    assert text_host._config(c) == (0, 60000)
    del c['qemu_dos']
    with pytest.raises(ValueError, match='binding'):
        text_host._config(c)


@pytest.mark.parametrize('change', [
    lambda c: c.update(state='legacy'), lambda c: c.update(checkpoint_prepare_guest_ms=500),
    lambda c: c.update(fair_play=False), lambda c: c.update(spatial_mode='story'),
    lambda c: c.update(qemu_dos=[]), lambda c: c.update(qemu_dos=None),
    lambda c: c['qemu_dos'].pop('qemu_firmware'), lambda c: c['qemu_dos'].pop('qemu_checkpoint_tool'),
    lambda c: c['qemu_dos'].update(qemu_disk_read_profile='auto'),
    lambda c: c['qemu_dos'].update(qemu_clock='standard'),
    lambda c: c['qemu_dos'].update(dos_file_mode='live'),
    lambda c: c['qemu_dos'].update(dos_boot_image=' '), lambda c: c.update(bindings=[]),
    lambda c: c['bindings'].append(c['bindings'][0]), lambda c: c['bindings'][0].update(space='linear'),
    lambda c: c['bindings'][0].update(address=4), lambda c: c['bindings'][0].update(source_offset=True),
    lambda c: c['bindings'][0].update(source_offset=-1), lambda c: c['bindings'][0].update(mask_hex='000000'),
    lambda c: c['bindings'][0].update(expected_hex='xx'), lambda c: c['bindings'][0].update(length=1),
])
def test_invalid_configuration_refuses_before_open_or_listen(monkeypatch, change):
    c = config()
    change(c)
    monkeypatch.setattr(text_host, 'Project', lambda path: pytest.fail('project opened'))
    with pytest.raises(ValueError):
        text_host.host(c, on_listen=lambda _: pytest.fail('endpoint published'))


@pytest.mark.parametrize('fault', ['none', 'earlier', 'concurrent', 'guest-exit', 'short', 'later'])
def test_only_an_ordinary_native_budget_can_prepare_the_player(fault):
    stop = dict(outcome='stopped', timed_out=False, session=dict(state='stopped',
        stop_reason=dict(kind='stopped', breakpoint_ids=[], native_reply='S02')),
        clock_budget=dict(deadline_reached=True, requested_delta_ns=400000000,
                          elapsed_ns=400000004, stopped_ns=400000007))
    if fault == 'earlier':
        stop['clock_budget']['deadline_reached'] = False
    if fault == 'concurrent':
        stop['session']['stop_reason']['breakpoint_ids'].append('early')
    if fault == 'guest-exit':
        stop['guest_exit'] = {}
    if fault == 'short':
        stop['clock_budget']['elapsed_ns'] = 399999999
    if fault == 'later':
        stop['clock_budget']['stopped_ns'] += 1
    calls = []

    def advance(delta, **options):
        calls.append((delta, options))
        return stop

    s = SimpleNamespace(clock_advance=advance, clock_observe=lambda: dict(virtual_ns=400000007))
    assert q._prepare(s, 0, 40000) is None
    if fault == 'none':
        assert q._prepare(s, 400, 40000)['guest_elapsed_ns'] == 400000004
    else:
        with pytest.raises(ValueError):
            q._prepare(s, 400, 40000)
    assert calls == [(400000000, {'timeout_ms': 30000})]


class _Session:
    _spatial_mode = 'physical'
    _fair_play = True
    _allow_assisted_travel = False
    guest_profile = dict(profile='dos', schema=1, machine={}, profile_sha256='profile',
                         boot_image=dict(size=1000, sha256='boot'))

    def __init__(self, project):
        self.project, self.version = project, project.version(1)
        self.fail = None
        self.epoch = self.reads = self.actions = self.saves = self.revision = 0
        self.state = {}
        self.mapping = dict(source_sha256=project.meta['source_sha256'], live=True,
                            runtime_base=0x12000, module_size=48,
                            live_ranges=[dict(runtime_address=0x12000, length=48)])
        self._new_vm()

    def _new_vm(self):
        self.session_id = str(self.epoch)
        self.vm = SimpleNamespace(inputs={'qemu_image': dict(sha256='verified')},
            machine_configuration={'cpus': 1}, checkpoint_virtual_size=1000,
            process=SimpleNamespace(poll=lambda: None),
            session_revision=SimpleNamespace(snapshot=lambda: dict(state_revision=self.revision)))

    def dos_process_info(self):
        return dict(state='active', source_mapping=self.mapping)

    def bind_runtime_memory(self, **recipe):
        assert recipe['address'] == 0x12000 and recipe['space'] == 'physical'
        if self.fail == 'bind':
            raise ValueError('private path')
        return dict(id='binding-' + str(self.epoch))

    def runtime_memory(self, name, length):
        assert length == 1 and name == 'attt'
        return dict(binding='binding-' + str(self.epoch),
                    witness_hex='changed' if self.epoch and self.fail == 'witness' else 'eb0100')

    def clock_observe(self):
        return dict(virtual_ns=10 + int(bool(self.epoch) and self.fail == 'clock'))

    def text_observe(self, revision, *, resource_root):
        self.reads += 1
        return dict(complete=self.fail != 'missing', context=dict(id=str(self.epoch), token=str(self.reads),
            title='Changed' if self.epoch and self.fail == 'view' else 'Board'),
            objects=[dict(id=str(self.epoch), label='square')], inventory=[],
            policy=dict(spatial_mode='physical', fair_play=True, assisted_travel=False))

    def text_act(self, revision, action, *, resource_root):
        self.actions += 1
        if self.fail == 'raise':
            raise ValueError('private detail')
        if self.fail == 'partial':
            return dict(status='incomplete', complete=False)
        return dict(status='success', complete=True)

    def call(self, method, args):
        assert args['session_id'] == self.session_id and args['timeout_ms'] == 4000
        if method == 'state.save':
            self.saves += 1
            artifact = 'machine-' + str(self.saves)
            self.state[artifact] = dict(artifact=artifact, version=1, sha256='machine-hash',
                                        metadata=dict(format=q.checkpoint_format(self)))
            return dict(completed=True, artifact=artifact,
                        sha256='changed' if self.fail == 'save-hash' else 'machine-hash')
        assert method == 'state.load'
        artifact = args['artifact']
        assert self.state[artifact]['sha256'] == args['sha256'] == 'machine-hash'
        self.epoch += 1
        if self.fail != 'old-owner':
            self.vm.process.poll = lambda: 0
        self._new_vm()
        return dict(completed=True, artifact=artifact, source_binding_restored=self.fail != 'source',
                    sha256='changed' if self.fail == 'load-hash' else 'machine-hash')


@pytest.fixture
def player(tmp_path, monkeypatch):
    root = tmp_path / 'original'
    root.mkdir()
    path = root / 'BOARD.COM'
    path.write_bytes(bytes.fromhex('eb0100') + bytes(45))
    with Project.create(tmp_path / 'channel.fdb', path, image='com') as project:
        revision = _author(project, root, path.read_bytes())
        manifest = q._manifest(project, 1, revision, root)
        session = _Session(project)
        monkeypatch.setattr(project, 'debug_state_info', session.state.__getitem__)
        yield q._Player(session, root, manifest, config()['bindings'], 4000)


def test_separate_slots_and_fresh_binding_on_reopen(player):
    p = player.session.project
    slots._init(p)
    old = '1' * 32
    slots._store(p, old, 'live', {'format': 'legacy'})
    assert player.load() == dict(complete=True, status='missing')
    saved = player.save()
    assert saved['status'] == 'saved'
    assert slots._resolve(p, 'live') == old
    assert slots._resolve(p, 'live', prefix=q.SLOT_PREFIX) == saved['checkpoint']
    assert player.load('id:' + old)['status'] == 'incomplete' and player.session.epoch == 0
    assert player.load('id:' + saved['checkpoint'])['status'] == 'restored'
    assert player.bindings['attt'] == 'binding-1'
    assert player.load()['status'] == 'restored' and player.bindings['attt'] == 'binding-2'


@pytest.mark.parametrize('drift', ['range', 'extent', 'source', 'liveness'])
def test_private_offsets_stay_within_the_original_module(player, drift):
    mapping = player.session.mapping
    if drift == 'range':
        mapping['live_ranges'][0]['length'] = 21
    if drift == 'extent':
        mapping['module_size'] = 21
    if drift == 'source':
        mapping['source_sha256'] = 'other'
    if drift == 'liveness':
        mapping['live'] = False
    with pytest.raises(ValueError):
        q._bind(player.session, player.recipes)


@pytest.mark.parametrize('cause', ['source', 'old-owner', 'load-hash', 'bind', 'witness', 'clock', 'view'])
def test_incomplete_restore_blocks_reads_actions_and_saves_until_exact_recovery(player, cause):
    checkpoint = player.save()['checkpoint']
    s = player.session
    s.fail = cause
    assert player.load() == dict(status='incomplete', complete=False) and s.epoch == 1
    assert player.load('missing')['complete'] is False
    assert player.observe() == {'complete': False}
    assert not player.act({})['complete'] and not player.save()['complete']
    assert s.actions == 0 and s.saves == 1
    s.fail = None
    assert player.load() == dict(status='restored', checkpoint=checkpoint, complete=True)
    assert player.observe()['complete'] and s.epoch == 2


@pytest.mark.parametrize('cause', ['machine', 'record', 'runtime', 'binding', 'resource', 'policy'])
def test_rejects_drift_before_machine_replacement(player, cause):
    s = player.session
    saved = player.save()['checkpoint']
    if cause == 'machine':
        s.state['machine-1']['sha256'] = 'different'
    if cause == 'record':
        s.project.db.execute('UPDATE player_checkpoints SET sha256=? WHERE id=?', ('different', saved))
    if cause == 'runtime':
        s.vm.machine_configuration['disk_read_profile'] = 'sync-pio'
    if cause == 'binding':
        player.recipes[0]['provenance'] = 'another recipe'
    if cause == 'resource':
        (player.root / 'unexpected.bin').write_bytes(b'changed')
    if cause == 'policy':
        s._fair_play = False
    assert player.load() == dict(status='incomplete', complete=False)
    assert s.epoch == 0 and s.actions == 0


@pytest.mark.parametrize('failure', ['raise', 'partial'])
def test_interrupted_turn_never_overwrites_last_slot_or_leaks_private_detail(player, failure):
    checkpoint = player.save()['checkpoint']
    player.session.fail = failure
    requests = [dict(op='act', action={}), dict(op='save'), dict(op='observe'), dict(op='act', action={})]
    stream = io.StringIO(''.join(json.dumps(item) + '\n' for item in requests))
    result = io.StringIO()
    text_host.serve_stream(player, stream, result)
    assert 'private' not in result.getvalue()
    replies = [json.loads(s) for s in result.getvalue().splitlines()]
    assert len(replies) == 4 and all(item['complete'] is False for item in replies)
    assert player.session.actions == player.session.saves == 1
    assert slots._resolve(player.session.project, 'live', prefix=q.SLOT_PREFIX) == checkpoint
    player.session.fail = None
    assert player.load()['checkpoint'] == checkpoint


def test_archive_reuse_excludes_actions_failed_publication_and_external_revisions(player):
    s = player.session
    original = player.save()['checkpoint']
    duplicate = player.save()['checkpoint']
    assert original != duplicate and s.saves == 1
    assert player.load()['status'] == 'restored'
    assert player.save('named')['status'] == 'saved' and s.saves == 1
    s.revision += 1
    assert player.save()['status'] == 'saved' and s.saves == 2
    prior = slots._resolve(s.project, 'live', prefix=q.SLOT_PREFIX)
    assert player.act({})['complete']
    s.fail = 'save-hash'
    assert player.save()['status'] == 'incomplete' and s.saves == 3
    assert slots._resolve(s.project, 'live', prefix=q.SLOT_PREFIX) == prior
    assert s.project.db.execute('SELECT count(*) FROM player_checkpoints').fetchone()[0] == 4
