"""Atomic publication and failure boundaries for DOS workspace exports."""
import hashlib
import os
from pathlib import Path

import pytest

import fdisbull.dos_file_layers as file_layers
from fdisbull.dos_file_layers import WorkspaceStore, capture_directory
from test_qemu_dos_history import project, session


@pytest.fixture
def store(session):
    session._artifact=lambda *args:session.project._debug_artifact(session.run_id,*args)
    return WorkspaceStore(session)


def _generation(store,tmp_path):
    root=tmp_path/'input';root.mkdir()
    (root/'SAVE.DAT').write_bytes(b'workspace-save-bytes')
    captured=capture_directory(root)
    generation=store.seal(captured['entries'],source_root=root,
                          source_identity=captured['root_identity'])
    return generation['artifact']


def _staged_names(directory):
    return sorted(path.name for path in directory.iterdir()
                  if path.name.startswith('.fdisbull-export-'))


def test_partial_staging_failure_never_publishes_destination(store,tmp_path,monkeypatch):
    generation=_generation(store,tmp_path)
    destination=tmp_path/'exported.dat'
    original_write=os.write
    calls=[]

    def interrupted_write(fd,data):
        calls.append(None)
        if len(calls)==1:
            return original_write(fd,data[:3])
        raise OSError('injected partial-write failure')

    monkeypatch.setattr(file_layers.os,'write',interrupted_write)
    with pytest.raises(OSError,match='partial-write'):
        store.export_file(generation,'SAVE.DAT',destination)
    assert not destination.exists()
    assert _staged_names(tmp_path)==[]


def test_final_name_collision_racing_publication_preserves_existing_bytes(store,tmp_path,monkeypatch):
    generation=_generation(store,tmp_path)
    destination=tmp_path/'exported.dat'
    original_link=os.link
    injected=[]

    def racing_link(src,dst,*,src_dir_fd=None,dst_dir_fd=None,follow_symlinks=True):
        if not injected:
            injected.append(None)
            fd=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600,dir_fd=dst_dir_fd)
            try:
                os.write(fd,b'concurrent-owner')
            finally:
                os.close(fd)
        return original_link(src,dst,src_dir_fd=src_dir_fd,dst_dir_fd=dst_dir_fd,
                             follow_symlinks=follow_symlinks)

    monkeypatch.setattr(file_layers.os,'link',racing_link)
    with pytest.raises(FileExistsError):
        store.export_file(generation,'SAVE.DAT',destination)
    assert destination.read_bytes()==b'concurrent-owner'
    assert _staged_names(tmp_path)==[]


def test_receipt_failure_keeps_durable_published_file_and_reports_no_replay(store,tmp_path,monkeypatch):
    generation=_generation(store,tmp_path)
    destination=tmp_path/'exported.dat'
    original_artifact=store.session._artifact

    def reject_receipt(name,kind,data,metadata):
        if kind=='workspace-export-receipt':
            raise OSError('injected receipt persistence failure')
        return original_artifact(name,kind,data,metadata)

    monkeypatch.setattr(store.session,'_artifact',reject_receipt)
    with pytest.raises(OSError,match='receipt persistence') as caught:
        store.export_file(generation,'SAVE.DAT',destination)
    assert destination.read_bytes()==b'workspace-save-bytes'
    assert caught.value.result['durable'] is True
    assert caught.value.result['receipt_persisted'] is False
    assert caught.value.result['publication']=='uncertain; do not replay'
    assert _staged_names(tmp_path)==[]


@pytest.mark.parametrize('failures', [('close-file',), ('close-directory',),
                                      ('close-file', 'close-directory')])
def test_export_close_fault_preserves_durable_receipt_and_closes_both(store, tmp_path, monkeypatch, failures):
    generation = _generation(store, tmp_path)
    destination = tmp_path / 'copy.dat'
    real_link, real_close = os.link, os.close
    called = []
    directories = []

    def link(src, dst, **options):
        real_link(src, dst, **options)
        directories.append(options['dst_dir_fd'])

    def close(fd):
        # Release the real descriptor, then simulate a late close error.
        # A second close of the same number must never be attempted.
        if not directories:
            return real_close(fd)
        which = 'close-directory' if fd == directories[0] else 'close-file'
        called.append(which)
        real_close(fd)
        if which in failures:
            raise OSError(which)

    with monkeypatch.context() as patch:
        patch.setattr(file_layers.os, 'link', link)
        patch.setattr(file_layers.os, 'close', close)
        with pytest.raises(OSError, match=failures[0]) as caught:
            store.export_file(generation, 'SAVE.DAT', destination)
    receipt = caught.value.result
    assert len(directories) == 1 and called == ['close-file', 'close-directory']
    assert receipt['durable'] is True and receipt['receipt_persisted'] is True
    assert receipt['publication'] == 'uncertain; do not replay'
    assert [item['operation'] for item in receipt['cleanup_errors']] == list(failures)
    assert receipt['sha256'] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert destination.read_bytes() == b'workspace-save-bytes' and not _staged_names(tmp_path)
    assert store.session.project.db.execute(
        "SELECT count(*) FROM debug_artifacts WHERE id=? AND kind='workspace-export-receipt'",
        (receipt['artifact'],)).fetchone()[0] == 1


def test_cleanup_errors_never_replace_a_partial_write(store, tmp_path, monkeypatch):
    generation = _generation(store, tmp_path)
    destination = tmp_path / 'copy.dat'
    primary = OSError('partial file write')
    write, close = os.write, os.close
    descriptors = []
    closed = []

    def partial(fd, data):
        descriptors.append(fd)
        write(fd, data[:3])
        raise primary

    def failed_unlink(name, **options):
        assert name.startswith('.fdisbull-export-')
        assert options['dir_fd'] != descriptors[0]
        descriptors.append(options['dir_fd'])
        raise OSError('staging cleanup failed')

    def release(fd):
        close(fd)
        if descriptors:
            closed.append(fd)
            raise OSError('late close error')

    with monkeypatch.context() as patch:
        patch.setattr(file_layers.os, 'write', partial)
        patch.setattr(file_layers.os, 'unlink', failed_unlink)
        patch.setattr(file_layers.os, 'close', release)
        with pytest.raises(OSError) as caught:
            store.export_file(generation, 'SAVE.DAT', destination)
    assert caught.value is primary and not destination.exists()
    assert len(descriptors) == 2 and closed == descriptors
    assert primary.result['durable'] is False
    assert [e['operation'] for e in primary.result['cleanup_errors']] == [
        'unlink-staging', 'close-file', 'close-directory']
    leftover, = _staged_names(tmp_path)
    assert (tmp_path / leftover).read_bytes() == b'wor'
    (tmp_path / leftover).unlink()


def test_receipt_error_precedes_file_close_error(store, tmp_path, monkeypatch):
    generation = _generation(store, tmp_path)
    destination = tmp_path / 'copy.dat'
    primary = OSError('journal interrupted')
    original = store.session._artifact
    close = os.close
    published = []

    def reject(name, kind, *args):
        if kind == 'workspace-export-receipt':
            published.append(destination.read_bytes())
            raise primary
        return original(name, kind, *args)

    def release(fd):
        close(fd)
        if published:
            raise OSError('late close fault')

    with monkeypatch.context() as patch:
        patch.setattr(store.session, '_artifact', reject)
        patch.setattr(file_layers.os, 'close', release)
        with pytest.raises(OSError) as caught:
            store.export_file(generation, 'SAVE.DAT', destination)
    assert caught.value is primary and published == [b'workspace-save-bytes']
    assert primary.result['durable'] and not primary.result['receipt_persisted']
    assert [e['operation'] for e in primary.result['cleanup_errors']] == ['close-file', 'close-directory']
    assert destination.read_bytes() == published[0] and not _staged_names(tmp_path)


def test_successful_publication_preserves_receipt_shape_and_private_mode(store,tmp_path):
    generation=_generation(store,tmp_path)
    destination=tmp_path/'exported.dat'
    receipt=store.export_file(generation,'SAVE.DAT',destination)
    assert receipt['generation']==generation
    assert receipt['destination']==str(destination)
    assert receipt['size']==len(b'workspace-save-bytes')
    assert receipt['sha256']==hashlib.sha256(b'workspace-save-bytes').hexdigest()
    assert receipt['durable'] is True and isinstance(receipt['artifact'],str)
    assert destination.read_bytes()==b'workspace-save-bytes'
    assert destination.stat().st_mode & 0o777==0o600
    assert _staged_names(tmp_path)==[]


@pytest.mark.parametrize('stage', ['write', 'file-sync', 'link', 'directory-sync'])
def test_no_space_left_records_the_last_verified_effect(store, tmp_path, monkeypatch, stage):
    import errno
    import stat
    from test_dos_workspace_dispatch import _failed_command
    generation = _generation(store, tmp_path)
    destination = tmp_path / 'copy.dat'
    real_write, real_sync, real_link = os.write, os.fsync, os.link
    attempts = []
    primary = OSError(errno.ENOSPC, 'no space left')

    def write(fd, data):
        if stage == 'write':
            attempts.append('write')
            real_write(fd, data[:3])
            raise primary
        return real_write(fd, data)

    def sync(fd):
        operation = 'directory-sync' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file-sync'
        if stage == operation:
            attempts.append(operation)
            raise primary
        return real_sync(fd)

    def link(*args, **kwargs):
        if stage == 'link':
            attempts.append('link')
            raise primary
        return real_link(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'write', write)
        patch.setattr(os, 'fsync', sync)
        patch.setattr(os, 'link', link)
        with pytest.raises(OSError) as caught:
            store.export_file(generation, 'SAVE.DAT', destination)
    assert caught.value is primary and attempts == [stage]
    effect = _failed_command(tmp_path, 'debug-workspace-export', primary)['result']
    assert primary.errno == effect['io_errno'] == errno.ENOSPC
    assert effect['stage'] == stage and not effect['durable'] and not effect['receipt_persisted']
    assert effect['publication'] == 'uncertain; do not replay'
    assert not _staged_names(tmp_path)
    assert not store.session.project.db.execute(
        "SELECT id FROM debug_artifacts WHERE kind='workspace-export-receipt'").fetchall()
    if stage == 'directory-sync':
        assert effect['destination_verified'] and destination.read_bytes() == b'workspace-save-bytes'
        assert effect['sha256'] == hashlib.sha256(destination.read_bytes()).hexdigest()
        assert effect['size'] == destination.stat().st_size
    else:
        assert not effect['destination_verified'] and not destination.exists()
        assert 'sha256' not in effect and 'size' not in effect
    assert (tmp_path / 'input' / 'SAVE.DAT').read_bytes() == b'workspace-save-bytes'
