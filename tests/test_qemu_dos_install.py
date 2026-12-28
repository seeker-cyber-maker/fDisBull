"""The local install check must reject a stale review without launching a guest."""
from hashlib import sha256
from unittest.mock import Mock

import pytest

from fdisbull import debugger, dos_migration, qemu_dos_process
from fdisbull.project import Project
from scripts import qemu_dos_offline as client
from scripts import verify_qemu_dos_install as check


@pytest.fixture(scope='module')
def current():
    return dos_migration.migration_status()


def test_check_respects_the_effective_review(current):
    if current['default_switch_gate']['eligible']:
        result = check.check_gate(current)
        assert (result['operations'], result['groups'], result['campaigns']) == (145, 18, 7)
        assert result['default_backend'] == 'dosbox' and result['native_backend'] == 'qemu-dos'
        assert result['automatic_runtime_fallback'] is result['dosbox_removal_permitted'] is False
    else:
        with pytest.raises(ValueError, match='Unexpected DOS selection'):
            check.check_gate(current)
        result = check.check_candidate(current, check.Path(dos_migration.__file__).parent)
        assert result['eligible_for_review'] is result['release_authorized'] is False
        assert (result['open_operations'], result['open_groups'], result['open_campaigns']) == (145, 18, 7)


@pytest.fixture
def complete():
    # Test only the verifier's report shape. This is independent of every
    # live decision, so even an unqualified checkout exercises each guard.
    from fdisbull.dos_surface_reviews import REQUIRED_CAMPAIGNS
    operations = [f'operation-{i:03}' for i in range(145)]
    report = {
        'status': 'qualified', 'runtime_validation': 'not_run',
        'default_backend': 'dosbox', 'native_backend': 'qemu-dos',
        'retained_fallback_backends': ['dosbox', 'dosbox-qemu'],
        'automatic_runtime_fallback': False, 'dosbox_removal_permitted': False,
        'policy': dict(automatic_runtime_fallback=False, dosbox_retirement_allowed=False,
                       all_inventory_rows_required_before_default_switch=True),
        'default_switch_gate': dict(eligible=True, unqualified_surfaces=0, unqualified_campaigns=[]),
        'inventory_counts': dict(public_methods=85, rpc_methods=37, extra_surfaces=23),
        'surface_reviews': dict(current=operations, stale={}, errors=[],
                                scopes={str(i): dict(methods=operations[i::18]) for i in range(18)}),
        'campaign_reviews': {name: dict(implementation_matches=True) for name in REQUIRED_CAMPAIGNS},
    }
    assert check.check_gate(report)['eligible_for_review']
    return report


@pytest.mark.parametrize('field', [
    'legacy', 'promote', 'automatic', 'remove', 'policy', 'gate', 'campaign', 'stale',
    'duplicate', 'missing', 'error', 'runtime',
])
def test_install_refuses_inconsistent_reports(complete, field):
    report = complete
    if field == 'legacy':
        report['retained_fallback_backends'].pop()
    elif field == 'promote':
        report['default_backend'] = 'qemu-dos'
    elif field == 'automatic':
        report['automatic_runtime_fallback'] = True
    elif field == 'remove':
        report['dosbox_removal_permitted'] = True
    elif field == 'policy':
        report['policy']['dosbox_retirement_allowed'] = True
    elif field == 'gate':
        report['default_switch_gate']['eligible'] = False
    elif field == 'campaign':
        report['campaign_reviews']['dosbox-fallback-rehearsal']['implementation_matches'] = False
    elif field == 'stale':
        report['surface_reviews']['stale'] = {'core-control': 'changed implementation'}
    elif field == 'duplicate':
        group = next(iter(report['surface_reviews']['scopes'].values()))
        group['methods'].append(group['methods'][0])
    elif field == 'missing':
        report['surface_reviews']['current'].pop()
    elif field == 'error':
        report['surface_reviews']['errors'] = ['changed decision']
    elif field == 'runtime':
        report['runtime_validation'] = 'passed'
    with pytest.raises(ValueError):
        check.check_gate(report)


def test_wrong_archive_digest_is_rejected_before_unpacking(tmp_path):
    bundle = tmp_path / 'client.pyz'
    bundle.write_bytes(b'not a client')
    with pytest.raises(ValueError, match='digest differs'):
        check.verify(bundle, '0' * 64, 'a' * 40, tmp_path)
    assert list(tmp_path.iterdir()) == [bundle]


def test_wrong_source_is_rejected_before_installation_reads(tmp_path, monkeypatch):
    bundle = tmp_path / 'client.pyz'
    bundle.write_bytes(b'fixture')
    offline = Mock(digest=client.digest)
    offline.unpack.return_value = {'source_commit': 'b' * 40}
    monkeypatch.setattr(check, '_client', lambda: offline)
    with pytest.raises(ValueError, match='source revision'):
        check.verify(bundle, sha256(b'fixture').hexdigest(), 'a' * 40, tmp_path)
    offline.installed.assert_not_called()


def test_cli_comparison_isolates_output_and_storage(tmp_path, monkeypatch):
    from fdisbull.output_limits import MAX_INLINE_BYTES

    external = tmp_path / 'elsewhere'
    monkeypatch.setenv('FDISBULL_OUTPUT_ARTIFACT_DIR', str(external))
    monkeypatch.setenv('FDISBULL_MAX_OUTPUT_BYTES', '1024')
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(external))
    command = Mock(return_value=b'{"ok":true}')
    monkeypatch.setattr(check.subprocess, 'check_output', command)
    assert check._cli_report(tmp_path) == {'ok': True}
    args = command.call_args.kwargs
    assert args['cwd'] == tmp_path
    env = args['env']
    assert env['FDISBULL_MAX_OUTPUT_BYTES'] == str(MAX_INLINE_BYTES)
    assert env['FDISBULL_OUTPUT_ARTIFACT_DIR'] == str(tmp_path / 'artifacts')
    assert env['FDISBULL_TARGET_STORE'] == str(tmp_path / 'objects')
    assert not external.exists()


def test_missing_runtime_never_reaches_a_process_or_the_default(tmp_path, monkeypatch):
    spawn = Mock(side_effect=AssertionError('unexpected child process'))
    legacy = Mock(side_effect=AssertionError('unexpected DOSBox launch'))
    monkeypatch.setattr(check.subprocess, 'Popen', spawn)
    monkeypatch.setattr(debugger, 'DebugSession', legacy)
    for key in ('FDISBULL_TARGET_STORE', 'FDISBULL_FREEDOS_RUNTIME'):
        monkeypatch.setenv(key, 'inherited')
    result = check.check_routes(tmp_path, client.executable(), candidate=True)
    assert set(result) == {'COM', 'MZ'}
    for row in result.values():
        assert row == dict(default_refusals=2, legacy_tail_refusals=1, missing_bridge=True, implicit_native_refused=True,
                           missing_freedos=True, persisted_runs=0)
    assert check.os.environ['FDISBULL_TARGET_STORE'] == check.os.environ['FDISBULL_FREEDOS_RUNTIME'] == 'inherited'
    spawn.assert_not_called()
    legacy.assert_not_called()


@pytest.mark.parametrize('kind', ['COM', 'MZ'])
def test_real_dispatch_preserves_argument_grammars(tmp_path, monkeypatch, kind):
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    game = tmp_path / 'game'
    game.mkdir()
    target = game / ('KEY.EXE' if kind == 'MZ' else 'EXIT.COM')
    target.write_bytes(client.executable() if kind == 'MZ' else bytes.fromhex('b8254ccd21'))
    marker = tmp_path / 'executable'
    options = {} if kind == 'MZ' else {'image': 'com'}
    legacy, native = Mock(), Mock()
    monkeypatch.setattr(debugger, 'DebugSession', legacy)
    monkeypatch.setattr(qemu_dos_process, 'QemuDOSProcessSession', native)
    with Project.create(tmp_path / 'profile.fdb', target, **options) as project:
        tail = 'A "B C"'
        with pytest.raises(ValueError, match='qemu-dos default unavailable'):
            project.debugger(marker, game, dos_arguments=tail)
        legacy.assert_not_called()
        assert project.debugger(marker, game, dos_arguments=tail, backend='dosbox') is legacy.return_value
        assert legacy.call_args.args == (project, marker, game)
        assert legacy.call_args.kwargs['dos_arguments'] == ['A', 'B C']
        native.assert_not_called()
        assert project.debugger(marker, game, backend='qemu-dos', dos_arguments=tail) is native.return_value
        assert native.call_args.args == (project, marker, game)
        assert native.call_args.kwargs['arguments'] == tail
        assert native.call_count == 1 and legacy.call_count == 1


@pytest.mark.parametrize('field', [
    'base', 'action', 'eligible', 'fallback', 'removal', 'default', 'partial', 'reasons',
    'qualified', 'explicit', 'windows', 'live', 'broken',
])
def test_candidate_cannot_be_mistaken_for_current_approvals(current, field):
    from copy import deepcopy

    app = check.Path(dos_migration.__file__).parent
    report = deepcopy(current)
    if field == 'base':
        report['default_candidate']['reviewed_base'] = '0' * 40
    elif field == 'action':
        report['default_candidate']['release_authorized'] = True
    elif field == 'eligible':
        report['default_switch_gate']['eligible'] = True
    elif field == 'fallback':
        report['automatic_runtime_fallback'] = True
    elif field == 'removal':
        report['dosbox_removal_permitted'] = True
    elif field == 'default':
        report['default_backend'] = 'dosbox'
    elif field == 'partial':
        report['default_switch_gate']['unqualified_surfaces'] -= 1
    elif field == 'reasons':
        report['surface_reviews']['stale']['core-control'] = 'missing file'
    elif field == 'qualified':
        report['campaign_reviews']['real-game-comparison']['implementation_matches'] = True
    elif field == 'explicit':
        report['retained_fallback_backends'].pop()
    elif field == 'windows':
        report['campaign_reviews']['windows-shared-core-regression']['evidence_sha256'] = '0' * 64
    elif field == 'live':
        report['runtime_validation'] = 'passed'
    elif field == 'broken':
        report['surface_reviews']['errors'].append('failure')
    with pytest.raises(ValueError):
        check.check_candidate(report, app)
