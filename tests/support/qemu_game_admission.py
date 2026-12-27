"""Opt-in independent original-game acceptance. Ordinary pytest runs are unchanged."""
import os
from pathlib import Path
import subprocess

import pytest


class NativeGames:
    def __init__(self):
        value = os.environ.get('FDISBULL_QEMU_DOS')
        if not value or not Path(value).expanduser().is_file() or not os.access(Path(value).expanduser(), os.X_OK):
            raise pytest.UsageError('--require-qemu-games requires an executable FDISBULL_QEMU_DOS')
        self.executable = Path(value).expanduser().resolve(strict=True)

    @pytest.fixture(autouse=True)
    def independent_game(self, monkeypatch, record_property):
        for name in tuple(os.environ):
            if name.startswith('FDISBULL_') and 'DOSBOX' in name:
                monkeypatch.delenv(name)
        monkeypatch.setenv('FDISBULL_REQUIRE_QEMU_DOS_OS', '1')
        original = subprocess.Popen
        machines = []
        unexpected = []

        def launch(args, *a, **kwargs):
            command = args if isinstance(args, (list, tuple)) else [args]
            binary = Path(os.fsdecode(kwargs.get('executable') or command[0]))
            if 'dosbox' in binary.name.lower():
                unexpected.append(binary.name)
                pytest.fail('DOSBox launched in a QEMU-only game selection')
            machine = '-machine' in command and '-qmp' in command
            if machine and binary.resolve() != self.executable:
                unexpected.append(binary.name)
                pytest.fail('Unexpected emulator in a QEMU-only game selection')
            process = original(args, *a, **kwargs)
            if machine:
                machines.append(process)
            return process

        monkeypatch.setattr(subprocess, 'Popen', launch)
        yield
        assert not unexpected
        assert machines, 'No selected QEMU machine launched for this case'
        assert all(p.poll() is not None for p in machines), 'A QEMU process was left running'
        record_property('qemu_game_machines_reaped', len(machines))
