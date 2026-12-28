"""The two legacy offline kits have their own DOSBox executable and state format."""
from unittest.mock import Mock

import pytest

from scripts import verify_chat_offline_kit, verify_offline_kit


@pytest.mark.parametrize('kit', [verify_offline_kit, verify_chat_offline_kit])
def test_offline_acceptance_uses_the_kit_launcher_even_if_the_default_changes(kit, tmp_path):
    project = Mock()
    root, directory = tmp_path / 'kit', tmp_path / 'work'
    session = kit.dos_debugger(project, root, directory)
    project.debugger.assert_called_once_with(root / 'bin/dosbox', directory, backend='dosbox')
    assert session is project.debugger.return_value
