"""Same original ATTT.COM actions under DOSBox-X, FreeDOS and EDR-DOS/QEMM."""
from hashlib import sha256
import json
import os


from support.dos_process_fixture import digest
from test_qemu_dos_game_parity_native import _complete_round, game_runtime
from test_qemu_qemm_native import qemm_disk, qemm_exec, v86_game


def test_three_runtime_game_states_and_text_agree(tmp_path, game_runtime, qemm_exec, record_property):
    check_v86_game_parity(tmp_path, game_runtime, qemm_exec, record_property)


def check_v86_game_parity(tmp_path, game_runtime, runtime, record_property):
    tool = os.environ['FDISBULL_QEMU_IMG']
    record_property('dosbox_sha256', digest(game_runtime['dosbox']))
    record_property('freedos_sha256', game_runtime['boot_sha256'])
    legacy = _complete_round(tmp_path / 'dosbox', game_runtime, qemu=False, checkpoint_tool=tool)
    freedos = _complete_round(tmp_path / 'freedos', game_runtime, qemu=True, checkpoint_tool=tool)
    assert legacy['observations'] == freedos['observations']
    assert legacy['terminal'] == freedos['terminal'] == dict(outcome='guest_exit', code=0)
    assert legacy['source_sha256'] == freedos['source_sha256'] == game_runtime['source_sha256']
    directory = tmp_path / 'paged'
    directory.mkdir()
    selected = v86_game(directory, runtime, record_property)
    labels = ['initial', 'q', '4', 'w', '5', 'win', 'reset']
    expected = [dict(label=row['label'], state=row['state'], text_sha256=sha256(row['text'].encode()).hexdigest())
                for row in legacy['observations'] if row['label'] in labels]
    assert [row['label'] for row in expected] == labels
    # Compare the game data, score and CP437 text. Every backend owns its
    # own checkpoint. Clock phase, font and raster equality are out of scope.
    assert selected == expected
    record_property('three_runtime_observations_sha256',
                    sha256(json.dumps(selected, sort_keys=True, separators=(',', ':')).encode()).hexdigest())
    record_property('matched_stops', len(labels))
