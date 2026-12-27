"""Independent native Player over the authored door. No emulator reference required."""
from importlib.util import find_spec
from pathlib import Path

import pytest

from fdisbull import player_checkpoints as slots
from fdisbull.project import Project
from fdisbull.qemu_text_host import SLOT_PREFIX
from support.dos_process_fixture import digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_scene_interaction_native import authored_door, _door_revisions
from test_qemu_text_host_native import _ObservedChannel, _connected


@pytest.fixture
def door_player(tmp_path, clock_runtime, clock_disk, mouse_inputs, monkeypatch, record_property):
    if find_spec('fdisbull_player') is None:
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'player'))
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    with authored_door(tmp_path, clock_runtime, clock_disk, mouse_inputs, prepare_ms=750) as live:
        debug, scene, _, pressed, root, _ = live
        workflow, projection = _door_revisions(debug.project, root, scene)
        database = debug.project.path
        author = debug.vm.process
    assert author.poll() == 0
    disk, source = tmp_path / 'mouse-boot.img', root / 'SCENE.COM'
    inputs = dict(program=source, mouse_boot=disk, driver=mouse_inputs['driver'],
                  qemu=clock_runtime['executable'], checkpoint=mouse_inputs['checkpoint'])
    hashes = {name: digest(path) for name, path in inputs.items()}
    config = dict(format='fdisbull-text-host-1', project=str(database), backend=str(clock_runtime['executable']),
        game_dir=str(root), projection=projection, prepare_guest_ms=750, fair_play=True, spatial_mode='physical',
        qemu_dos=dict(dos_boot_image=str(disk), dos_mcopy=str(clock_runtime['mcopy']),
            qemu_firmware=str(clock_runtime['firmware']), qemu_checkpoint_tool=str(mouse_inputs['checkpoint']),
            dos_startup_batch='FDAUTO.BAT', qemu_retrace='precise'))
    yield config, workflow, pressed
    assert {name: digest(path) for name, path in inputs.items()} == hashes
    for name, value in hashes.items():
        record_property(name + '_sha256', value)


class _DoorChannel(_ObservedChannel):
    """Check the actual driver and one retained pixel on the owner thread only."""
    def snapshot(self):
        session = self.debug
        owner = session.vm.process
        if owner is not self.owners[-1]:
            self.owners.append(owner)
        assert session._spatial_mode == 'physical' and session._fair_play
        assert not session._allow_assisted_travel
        state = session.observe_int33_mouse()
        frame = state['raster']
        probe = session.video_frame_probe([[3, 1]], stream=frame['stream'], frame_id=frame['frame_id'])
        return dict(ns=state['clock']['virtual_ns'], pixel=probe['samples'][0]['rgb'],
                    digest=frame['native_pixel_sha256'], frame=frame['frame_id'], buttons=state['buttons'],
                    position=state['position'], edges=state['button_edges'])


def _request(client):
    view = client.observe()
    assert view['complete'] and view['policy']['fair_play']
    door, = view['objects']
    assert door['label'] == 'Door' and door['verbs'] == ['open']
    return dict(verb='open', target=door['id'], context_token=view['context']['token'])


def test_player_click_reopens_original_raster_without_advancing(door_player, monkeypatch, record_property):
    config, workflow, _ = door_player
    events, owners = [], []
    with _connected(config, monkeypatch, events, owners, observer=_DoorChannel) as client:
        assert client.load()['status'] == 'missing'
        saved = client.save()
        assert saved['status'] == 'saved'
        request = _request(client)
        assert client.act(request) == dict(status='success', complete=True, message='Action completed.')
        assert client.observe()['objects'][0]['verbs'] == []
    assert [row[1] for row in events] == ['missing', 'saved', 'success']
    before, opened = events[-1][2:]
    assert events[1][2] == events[1][3] == before
    assert before['pixel'] == [0, 0, 0] and opened['pixel'] != before['pixel']
    assert opened['position'] == before['position'] and opened['buttons'] == before['buttons'] == 0
    for edge in ('press', 'release'):
        assert opened['edges'][edge]['left']['count'] == before['edges'][edge]['left']['count'] + 1
    assert opened['ns'] > before['ns'] and opened['frame'] > before['frame']
    with _connected(config, monkeypatch, events, owners, observer=_DoorChannel) as client:
        assert client.load() == dict(status='restored', checkpoint=saved['checkpoint'], complete=True)
        assert len(owners) == 3 and owners[1].poll() == 0
        assert events[-1][3] == before
        current = _request(client)
        assert current['target'] != request['target'] and current['context_token'] != request['context_token']
        assert client.act(request)['status'] == 'rejected'
        assert events[-1][2] == events[-1][3] == before
        assert client.act(current)['status'] == 'success'
        assert events[-1][3] == opened
    assert all(owner.poll() == 0 for owner in owners)
    with Project(config['project']) as project:
        history = project.debug_workflow_receipts(workflow)
        assert [row['status'] for row in history] == ['started', 'returned'] * 2
        assert all(row['result']['input']['effect'] == 'press_and_release_observed' for row in history[1::2])
        assert slots._resolve(project, 'live', prefix=SLOT_PREFIX) == saved['checkpoint']
    for name, event in [('closed', before), ('opened', opened)]:
        record_property(name + '_frame_sha256', event['digest'])
        record_property(name + '_virtual_ns', event['ns'])


def test_command_line_player_restores_changed_door_without_a_second_click(tmp_path, door_player):
    from test_qemu_text_host_cli_native import _run_turn

    config, workflow, _ = door_player
    first = _run_turn(tmp_path, config, ['open Door'], 1)
    assert first['restore']['status'] == 'missing'
    reopened = _run_turn(tmp_path, config, [], 2)
    assert reopened['restore'] == dict(status='restored', complete=True, checkpoint=first['checkpoint']['checkpoint'])
    with Project(config['project']) as project:
        prior = slots._document(project, first['checkpoint']['checkpoint'])
        current = slots._document(project, reopened['checkpoint']['checkpoint'])
        assert prior['state'] == current['state'] and prior['observation'] == current['observation']
        started, done = project.debug_workflow_receipts(workflow)
        assert started['status'] == 'started' and done['status'] == 'returned'
        assert done['result']['input']['effect'] == 'press_and_release_observed'
        assert done['result']['after']['predicate_matched'] is True


def test_player_press_interruption_keeps_the_previous_slot(door_player):
    from fdisbull.qemu_text_host import open_player
    from fdisbull_player.live import LiveSession

    config, workflow, pressed = door_player
    with Project(config['project']) as project:
        with open_player(project, config, 60000) as (debug, channel, prepared):
            owner = debug.vm.process
            assert prepared['frame_elapsed_ns'] > 0
            live = LiveSession(channel)
            previous = live.run_turn([])['checkpoint']
            assert previous['status'] == 'saved'
            point = debug.breakpoint(pressed)['breakpoint_id']
            result = live.run_turn(['open Door', 'open Door'])
            assert result['status'] == 'incomplete' and result['checkpoint']['status'] == 'incomplete'
            assert len(result['outcomes']) == 1 and result['outcomes'][0]['status'] == 'incomplete'
            assert channel.observe() == {'complete': False}
            assert channel.act({})['status'] == 'incomplete'
            assert slots._resolve(project, 'live', prefix=SLOT_PREFIX) == previous['checkpoint']
            started, failed = project.debug_workflow_receipts(workflow)
            assert started['status'] == 'started' and failed['status'] == 'failed'
            action = failed['scene_action']
            assert action['stop']['session']['stop_reason']['breakpoint_ids'] == [point]
            assert action['next_action'] == 'release_owned_button' and action['input']['release'] is None
            lease = action['input']['lease']
            assert list(debug.input_state()['leases']) == [lease]
            debug.delete_breakpoint(point)
            debug.mouse_button_up(lease)
            debug.clock_advance(50_000_000)
            assert channel.save()['status'] == 'incomplete'
        assert owner.poll() == 0
        with open_player(project, config, 60000) as (debug, channel, _):
            original = debug.vm.process
            assert channel.load() == dict(status='restored', complete=True, checkpoint=previous['checkpoint'])
            restored = debug.vm.process
            assert original.poll() == 0 and restored is not original
            assert _request(channel)['verb'] == 'open'
            assert len(project.debug_workflow_receipts(workflow)) == 2
        assert restored.poll() == 0


@pytest.mark.parametrize('drift', ['owner', 'reference'])
def test_frame_player_quarantines_drift_without_replacing_good_slot(door_player, monkeypatch, drift):
    from hashlib import sha256
    from io import BytesIO
    from PIL import Image
    from fdisbull.qemu_text_host import open_player

    config, workflow, _ = door_player
    with Project(config['project']) as project:
        with open_player(project, config, 60000) as (debug, channel, _):
            request = _request(channel)
            saved = channel.save()['checkpoint']
            owner = debug.vm.process
            state = slots._document(project, saved)['state']
            if drift == 'reference':
                # Another valid PNG under the same artifact ID cannot authorize
                # the old slot. Simulate the substitution only at the reader.
                snapshot = project._scene_snapshot
                def changed(artifact, version):
                    row, meta = snapshot(artifact, version)
                    with Image.open(BytesIO(row['data'])) as image:
                        image.putpixel((318, 199), (1, 2, 3))
                        data = BytesIO()
                        image.save(data, format='PNG')
                        rgb = sha256(image.tobytes()).hexdigest()
                    payload = data.getvalue()
                    digest = sha256(payload).hexdigest()
                    return (dict(row, data=payload, sha256=digest),
                            dict(meta, sha256=digest, pixel_sha256=rgb))
                monkeypatch.setattr(project, '_scene_snapshot', changed)
                assert channel.load()['status'] == 'incomplete'
                assert debug.vm.process is owner and owner.poll() is None
            else:
                # A legitimate load performed outside the channel leaves the
                # same pixels but a different process and no Player authority.
                assert debug.call('state.load', dict(state, session_id=debug.session_id, timeout_ms=60000))['completed']
                assert debug.vm.process is not owner and owner.poll() == 0
            current = debug.vm.process
            assert channel.observe() == {'complete': False}
            assert channel.save()['status'] == 'incomplete'
            assert channel.act(request)['status'] == 'incomplete'
            assert slots._resolve(project, 'live', prefix=SLOT_PREFIX) == saved
            assert not project.debug_workflow_receipts(workflow)
        assert owner.poll() == current.poll() == 0
