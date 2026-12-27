"""The command-line host and Player run as independent, fresh processes."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import select
import subprocess
import sys

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemu_child_python import child_pythonpath
from test_qemu_dos_game_parity_native import qemu_game_runtime
from test_qemu_text_game_native import MOVES, _author
from test_qemu_text_host_native import _options


def _run_turn(tmp_path, config, commands, sequence):
    import fdisbull_player

    file = tmp_path / f'host-{sequence}.json'
    file.write_text(json.dumps(config))
    # Select only the imported products, from outside the working tree. The
    # two processes get no emulator environment selector, even when present
    # in a developer shell or during a paired test selection.
    env = {k: v for k, v in os.environ.items() if not k.startswith('FDISBULL_')}
    env.update(FDISBULL_TARGET_STORE=str(tmp_path / 'objects'),
               FDISBULL_OUTPUT_ARTIFACT_DIR=str(tmp_path / 'output'))
    host_env = dict(env, PYTHONPATH=child_pythonpath())
    player_env = dict(env, PYTHONPATH=str(Path(fdisbull_player.__file__).resolve().parents[1]))
    cmd = [sys.executable, '-B', '-P', '-m']
    with (tmp_path / f'host-{sequence}.log').open('wb') as log, subprocess.Popen(
            [*cmd, 'fdisbull', 'text-host', str(file)], cwd=tmp_path, stdin=subprocess.DEVNULL,
            env=host_env, stdout=subprocess.PIPE, stderr=log) as host:
        try:
            assert select.select([host.stdout], [], [], 100)[0], 'Host did not publish a local endpoint'
            line = host.stdout.readline(32769)
            assert line.endswith(b'\n') and len(line) <= 32768
            message = json.loads(line)
            assert 'text_player_endpoint' in message, message.get('error')
            endpoint = message['text_player_endpoint']
            assert endpoint['host'] == '127.0.0.1' and endpoint['policy'] == dict(
                spatial_mode='physical', assisted_travel=False, fair_play=True)
            assert endpoint['preparation']['guest_elapsed_ns'] >= 750_000_000
            credential = Path(endpoint['password_file'])
            turn = subprocess.run([*cmd, 'fdisbull_player', '--live',
                '--connect', '127.0.0.1:' + str(endpoint['port']),
                '--connect-password-file', str(credential)], cwd=tmp_path, env=player_env,
                input=json.dumps({'commands': commands}) + '\n', text=True, capture_output=True, timeout=150)
            assert turn.returncode == 0, turn.stderr
            assert len(turn.stdout.splitlines()) == 1
            assert all(s not in turn.stdout for s in (str(tmp_path), 'password_file', 'witness_hex',
                                                       'source_mapping', 'context_token', 'qemu-dos:'))
            result = json.loads(turn.stdout)
            assert result['status'] == 'complete' and result['checkpoint']['status'] == 'saved', result
            assert [o['status'] for o in result['outcomes']] == ['success'] * len(commands)
            assert host.wait(timeout=90) == 0 and not credential.exists()
            assert json.loads(host.stdout.readline(32769))['status'] == 'disconnected'
            return result
        finally:
            if host.poll() is None:
                # Give the host its own accept/read and orderly close interval.
                try:
                    host.wait(timeout=90)
                except subprocess.TimeoutExpired:
                    host.terminate()
                    host.wait(timeout=10)
                    raise


def test_original_player_cli_resumes_with_no_reference_backend(tmp_path, qemu_game_runtime, record_property,
                                                            monkeypatch):
    if find_spec('fdisbull_player') is None:
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'player'))
    # Author and reopen with the same private external object store.
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    runtime = qemu_game_runtime
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    source.write_bytes(runtime['source_bytes'])
    database = tmp_path / 'game.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
        projection = _author(project, game, runtime['source_bytes'])
    config = _options(runtime, database, game, projection)
    commands = ['play ' + label for _, label, _ in MOVES]
    one = _run_turn(tmp_path, config, commands[:4], 1)
    assert one['restore']['status'] == 'missing'
    two = _run_turn(tmp_path, config, commands[4:], 2)
    assert two['restore']['status'] == 'restored'
    assert two['restore']['checkpoint'] == one['checkpoint']['checkpoint']
    terminal = _run_turn(tmp_path, config, [], 3)
    assert terminal['restore']['checkpoint'] == two['checkpoint']['checkpoint']
    assert terminal['restore']['status'] == 'restored'
    with Project(database) as project:
        records = project.debug_workflow_receipts('round')
        assert [r['status'] for r in records] == ['started', 'returned'] * 5
        assert all(r['result']['input']['completed'] for r in records[1::2])
        rows = project.db.execute('SELECT document FROM player_checkpoints ORDER BY rowid').fetchall()
        assert len(rows) == 3
        documents = [json.loads(row['document']) for row in rows]
        assert documents[1]['observation'] == documents[2]['observation']
        assert documents[1]['state'] == documents[2]['state']
        assert documents[0]['state'] != documents[1]['state']
        assert terminal['checkpoint']['checkpoint'] != two['checkpoint']['checkpoint']
        assert documents[0]['observation']['virtual_ns'] < documents[1]['observation']['virtual_ns']
        for doc in documents:
            assert project.debug_state_info(doc['state']['artifact'])['sha256'] == doc['state']['sha256']
    assert source.read_bytes() == runtime['source_bytes']
    assert digest(runtime['boot']['image']) == runtime['boot']['prepared_sha256']
    record_property('selected_qemu_sha256', digest(runtime['qemu']))
    record_property('terminal_virtual_ns', documents[2]['observation']['virtual_ns'])
    record_property('completed_inputs', 5)
    record_property('host_and_player_pairs', 3)
