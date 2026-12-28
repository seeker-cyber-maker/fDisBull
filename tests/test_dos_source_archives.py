"""Legacy references are explicit audit inputs, never part of either source archive."""
from hashlib import sha256
import json
from zipfile import ZipFile

import pytest

from scripts import verify_dos_source_archives as check


@pytest.fixture
def reference(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    directory = root / 'patches'
    pins = {}
    for name in check.PATCHES:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = name.encode()
        pins[check.PREFIX + name] = sha256(data).hexdigest()
        path.write_bytes(data)
    ledger = root / 'src/fdisbull/data/dos-migration.json'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'surface_reviews': {'native-display-window': {'native_inputs': pins}}}))
    monkeypatch.setattr(check.coverage, 'ROOT', root)
    return directory


@pytest.mark.parametrize('name', check.PATCHES)
@pytest.mark.parametrize('damage', ('changed', 'missing', 'redirected'))
def test_both_separate_references_are_required(reference, name, damage):
    source = reference / name
    if damage == 'changed':
        source.write_bytes(b'different revision')
    elif damage == 'missing':
        source.unlink()
    else:
        other = source.rename(reference / 'moved.patch')
        source.symlink_to(other)
    with pytest.raises(ValueError, match='DOSBox-X reference'):
        check.references(reference)


def archive_file(root, member='fdisbull-1.0.0/tests/test_example.py'):
    archive = root / 'fdisbull-1.0.0-tool.zip'
    with ZipFile(archive, 'x') as package:
        package.writestr(member, b'raise AssertionError("never execute archive members")')
    data = archive.read_bytes()
    return archive, dict(name=archive.name, size_bytes=len(data), sha256=sha256(data).hexdigest())


def test_archive_must_match_receipt_before_inspection(tmp_path, monkeypatch):
    archive, pin = archive_file(tmp_path)
    archive.write_bytes(archive.read_bytes() + b'changed')
    monkeypatch.setattr(check.dist, 'check_archive', lambda _: pytest.fail('unverified input'))
    with pytest.raises(ValueError, match='receipt'):
        check.check_role(archive, pin, '1.0.0', {})


@pytest.mark.parametrize('name', ['other/tests/file', 'fdisbull-1.0.0/experimental/extra.patch',
                                  'fdisbull-1.0.0/' + check.PREFIX + check.PATCHES[0]])
def test_reference_cannot_come_from_an_archive(tmp_path, monkeypatch, name):
    archive, pin = archive_file(tmp_path, name)
    monkeypatch.setattr(check.dist, 'check_archive', lambda _: None)
    with pytest.raises(ValueError, match='Unexpected source archive member'):
        check.check_role(archive, pin, '1.0.0', {})


@pytest.mark.parametrize('problem', [None, 'errors', 'stale_reviews', 'open_campaigns', 'open_surfaces'])
def test_supplements_only_the_two_inputs_and_requires_current_reviews(reference, monkeypatch, problem):
    archive, pin = archive_file(reference.parent)
    supplied = check.references(reference)
    roots = []
    monkeypatch.setattr(check.dist, 'check_archive', lambda _: None)

    def audit(root, *, require_current_reviews):
        roots.append(root)
        assert require_current_reviews is True
        assert set(supplied) == {check.PREFIX + name for name in check.PATCHES}
        assert {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()} == {
            'tests/test_example.py', *supplied,
        }
        assert all((root / path).read_bytes() == data for path, data in supplied.items())
        report = dict(errors=[], stale_reviews={}, open_campaigns=[], open_surfaces=0,
                      history_required=False, unavailable_history=['earlier-record'])
        if problem:
            report[problem] = 1 if problem == 'open_surfaces' else ['changed']
        return report

    monkeypatch.setattr(check.coverage, 'audit', audit)
    if problem:
        with pytest.raises(ValueError, match='failed DOS review'):
            check.check_role(archive, pin, '1.0.0', supplied)
    else:
        result = check.check_role(archive, pin, '1.0.0', supplied)
        assert result['archive_sha256'] == pin['sha256']
        assert result['unavailable_history'] == ['earlier-record']
    assert len(roots) == 1 and not roots[0].exists()
    assert check.references(reference) == supplied
    assert sha256(archive.read_bytes()).hexdigest() == pin['sha256']


@pytest.fixture(scope='module')
def candidate_audit():
    return check.coverage.audit(check.coverage.ROOT, require_current_reviews=True)


@pytest.mark.parametrize('defect', [
    'partial', 'campaign', 'wrong-group', 'other-change', 'error', 'missing-candidate',
    'wrong-evidence', 'release', 'stale-trusted-tree', 'wrong-total',
])
def test_candidate_archive_cannot_hide_another_change(defect, monkeypatch, candidate_audit):
    from copy import deepcopy

    expected = deepcopy(candidate_audit)

    def audit(root, *, require_current_reviews):
        assert root == check.coverage.ROOT and require_current_reviews is True
        return expected

    monkeypatch.setattr(check.coverage, 'audit', audit)
    check._candidate_archive(check.coverage.ROOT, expected)
    report = deepcopy(expected)
    if defect == 'partial':
        report['open_surfaces'] += 1
    elif defect == 'campaign':
        report['open_campaigns'].append('real-game-comparison')
    elif defect == 'wrong-group':
        report['stale_reviews']['unknown'] = 'unexpected review'
    elif defect == 'other-change':
        report['stale_reviews']['core-control'] = 'missing test'
    elif defect == 'error':
        report['errors'].append('bad inventory')
    elif defect == 'missing-candidate':
        del report['candidate_review']
    elif defect == 'wrong-evidence':
        report['candidate_review']['assessment_sha256'] = '0' * 64
    elif defect == 'release':
        report['candidate_review']['release_authorized'] = True
    elif defect == 'stale-trusted-tree':
        expected['stale_reviews']['source-and-protected-dos'] = 'changed implementation'
    elif defect == 'wrong-total':
        report['surfaces'] = 144
    with pytest.raises(ValueError, match='complete local review'):
        check._candidate_archive(check.coverage.ROOT, report)


@pytest.mark.parametrize('candidate', [False, True])
def test_candidate_archive_requires_explicit_mode_and_strict_audit(tmp_path, monkeypatch, candidate):
    archive, pin = archive_file(tmp_path)
    monkeypatch.setattr(check.dist, 'check_archive', lambda _: None)
    calls = []
    identity = check._sibling('verify_qemu_dos_install').candidate_identity()

    def audit(root, *, require_current_reviews):
        assert require_current_reviews is True
        assert (root / 'tests/test_example.py').is_file()
        return dict(candidate_review=identity, errors=[], stale_reviews={}, open_surfaces=0, open_campaigns=[])

    def validate(root, report):
        assert report['candidate_review'] == identity
        calls.append(root)

    monkeypatch.setattr(check.coverage, 'audit', audit)
    monkeypatch.setattr(check, '_candidate_archive', validate)
    if candidate:
        result = check.check_role(archive, pin, '1.0.0', {}, candidate=True)
        assert result['release_authorized'] is result['activation_authorized'] is False
        assert result['candidate_review'] == identity and len(calls) == 1
    else:
        with pytest.raises(ValueError, match='--candidate'):
            check.check_role(archive, pin, '1.0.0', {})
        assert not calls
