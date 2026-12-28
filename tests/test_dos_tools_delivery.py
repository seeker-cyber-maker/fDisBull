"""Installed-surface declarations and authored CLI behavior."""
import json
from pathlib import Path
import tomllib

import pytest

from fdisbull.dos_tools import main
from test_rtlink import authored

ROOT=Path(__file__).resolve().parents[1]


def test_console_entry_and_indexed_skill_are_packaged():
    project=tomllib.loads((ROOT/'pyproject.toml').read_text())
    assert project['project']['scripts']['fdisbull-dos']=='fdisbull.dos_tools:main'
    from fdisbull.cli import AGENT_SKILLS
    # The existing reference stays indexed; no invisible companion skill.
    assert 'references/formats-and-media.md' in AGENT_SKILLS['fdisbull-investigate']['guides']
    reference=(ROOT/'src/fdisbull/skills/fdisbull-investigate/references/formats-and-media.md').read_text()
    for text in ('e_lfanew','PSP','RTLink','--argument=-p','GAME.INS','not a runnable EXE','protected-mode selector'):
        assert text in reference


def test_additive_methods_and_disassembly_cli(tmp_path,capsys):
    assert main(['methods'])==0
    methods=json.loads(capsys.readouterr().out)
    assert 'rtlink-inspect' in methods['result']['commands']
    target=tmp_path/'authored.exe';target.write_bytes(authored())
    assert main(['rtlink-disasm',str(target),'--overlay','2','--count','1'])==0
    response=json.loads(capsys.readouterr().out)
    assert response['ok'] and response['result']['instructions'][0]['mnemonic']=='push'
    assert main(['rtlink-disasm',str(target),'--overlay','99'])==1
    assert not json.loads(capsys.readouterr().out)['ok']


def test_tools_route_exact_qemu_launch_to_the_shared_debug_workspace(monkeypatch, capsys):
    from fdisbull import cli, dos_tools

    launches = []
    monkeypatch.setattr(dos_tools, 'serve', lambda *a: pytest.fail('Unexpected DOSBox route'))

    def launch(project, debug_launch):
        launches.append((project, debug_launch))
        return 0

    monkeypatch.setattr(cli, 'serve', launch)
    assert main(['methods']) == 0
    description = json.loads(capsys.readouterr().out)['result']
    assert description['debug_backends'] == ['dosbox', 'qemu-dos']
    assert description['default_backend'] == 'qemu-dos'
    assert description['default_scope'] == 'new-com-mz-launches'
    assert description['automatic_runtime_fallback'] is False
    tail = '  -p  CAFÉ.TXT '
    args = ['debug', 'one.fdb', '--backend', 'qemu-dos', '--executable', 'qemu', '--game-dir', 'game',
            '--dos-arguments', tail, '--qemu-transport', 'pipe', '--qemu-clock', 'virtual',
            '--dos-boot-image', 'boot.img', '--dos-mcopy', 'copy', '--boot-timeout-ms', '45000',
            '--qemu-checkpoint-tool', 'tool', '--qemu-firmware', 'firmware', '--qemu-retrace', 'precise',
            '--qemu-audio', 'pc-speaker', '--qemu-key-repeat-profile', 'dosbox-millisecond',
            '--guest-profile', 'dos', '--window', '--fair-play', '--version', '2']
    assert main(args) == 0
    assert launches == [('one.fdb', dict(backend='qemu-dos', executable='qemu', game_dir='game',
        dos_arguments=tail, qemu_transport='pipe', qemu_clock='virtual', dos_boot_image='boot.img',
        dos_mcopy='copy', boot_timeout_ms=45000, qemu_checkpoint_tool='tool', qemu_firmware='firmware',
        qemu_retrace='precise', qemu_audio='pc-speaker', qemu_key_repeat_profile='dosbox-millisecond',
        guest_profile='dos', window=True, fair_play=True, version=2))]
    assert main(args[:8] + ['--dos-directory', 'root', '--freedos-runtime', 'kit',
                            '--dos-file-mode', 'checkpointed', '--dos-generation', 'saved']) == 0
    assert launches[-1][1] == dict(backend='qemu-dos', executable='qemu', game_dir='game',
        dos_directory='root', freedos_runtime='kit', dos_file_mode='checkpointed', dos_generation='saved',
        window=False, fair_play=False)


@pytest.mark.parametrize('extra', [
    ['--backend', 'qemu-dos', '--argument=-p'], ['--backend', 'qemu-dos', '--cd-image='],
    ['--argument=-p'], ['--cd-image='],
    *[['--backend', 'dosbox', *option] for option in (
        ['--dos-arguments='], ['--qemu-clock', 'standard'], ['--dos-directory', 'tree'],
        ['--boot-timeout-ms', '240000'], ['--dos-boot-image', 'boot'], ['--qemu-firmware', 'bios'])],
])
def test_mixed_profile_refuses_before_any_workspace(extra, monkeypatch, capsys):
    from fdisbull import cli, dos_tools

    def unexpected(*args, **kwargs):
        pytest.fail('Conflicting launch reached the workspace')

    monkeypatch.setattr(dos_tools, 'serve', unexpected)
    monkeypatch.setattr(cli, 'serve', unexpected)
    assert main(['debug', 'x.fdb', '--executable', 'backend', '--game-dir', 'game', *extra]) == 1
    refusal = json.loads(capsys.readouterr().out)
    assert not refusal['ok'] and 'qemu-dos' in refusal['error']['message']


def test_tools_keep_explicit_tokenized_dosbox(monkeypatch):
    from fdisbull import dos_tools

    launches = []
    monkeypatch.setattr(dos_tools, 'serve', lambda *args: launches.append(args) or 0)
    args = ['--backend', 'dosbox']
    assert main(['debug', 'original', '--executable', 'dosbox', '--game-dir', 'game',
                 '--argument=-p', '--cd-image', 'GAME.INS', *args]) == 0
    assert launches == [('original', dict(executable='dosbox', game_dir='game', arguments=['-p'],
        cd_image='GAME.INS', version=None, window=False, fair_play=False))]
