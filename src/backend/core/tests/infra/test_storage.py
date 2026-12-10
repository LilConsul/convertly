import hashlib
import os

import pytest

from convertly_core.infra.storage import LocalStorage, Storage, sha256_file

SHA = hashlib.sha256(b"hello").hexdigest()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "store")


def _staged(storage, data=b"hello"):
    path = storage.temp_path(".txt")
    path.write_bytes(data)
    return path


def test_local_storage_is_a_storage(storage):
    assert isinstance(storage, Storage)


def test_storage_missing_a_method_cannot_be_instantiated():
    # Every abstract method but `finish_save`, taken from LocalStorage.
    methods = {name: getattr(LocalStorage, name) for name in Storage.__abstractmethods__}
    del methods["finish_save"]
    incomplete = type("Incomplete", (Storage,), methods)

    with pytest.raises(TypeError, match="finish_save"):
        incomplete()


def test_blobs_are_content_addressed(storage, tmp_path):
    storage.save_file(_staged(storage), SHA)

    assert storage.path(SHA) == tmp_path / "store" / "blobs" / SHA[:2] / SHA[2:4] / SHA
    assert storage.path(SHA).read_bytes() == b"hello"
    assert storage.exists(SHA)


def test_save_moves_the_staged_file(storage):
    staged = _staged(storage)

    assert storage.save_file(staged, SHA) is True

    assert not staged.exists()


def test_saving_existing_content_keeps_one_blob_and_the_staged_file(storage):
    storage.save_file(_staged(storage), SHA)
    staged = _staged(storage)

    assert storage.save_file(staged, SHA) is False

    assert staged.read_bytes() == b"hello"
    assert storage.path(SHA).read_bytes() == b"hello"


def test_finish_save_drops_the_staged_copy_of_a_stored_blob(storage):
    storage.save_file(_staged(storage), SHA)
    staged = _staged(storage)
    storage.save_file(staged, SHA)

    storage.finish_save(staged, SHA)

    assert not staged.exists()
    assert storage.path(SHA).read_bytes() == b"hello"


def test_finish_save_restores_a_blob_deleted_meanwhile(storage):
    storage.save_file(_staged(storage), SHA)
    staged = _staged(storage)
    storage.save_file(staged, SHA)
    storage.delete(SHA)

    storage.finish_save(staged, SHA)

    assert not staged.exists()
    assert storage.path(SHA).read_bytes() == b"hello"


def test_finish_save_after_a_save_that_moved_the_file_does_nothing(storage):
    staged = _staged(storage)
    storage.save_file(staged, SHA)

    storage.finish_save(staged, SHA)

    assert storage.path(SHA).read_bytes() == b"hello"


def test_detach_moves_the_blob_out_to_a_staged_path(storage):
    storage.save_file(_staged(storage), SHA)

    detached = storage.detach(SHA)

    assert detached is not None
    assert detached.read_bytes() == b"hello"
    assert detached.parent == storage.temp_path().parent
    assert not storage.exists(SHA)


def test_detached_blob_is_not_a_stale_temp_file(storage):
    storage.save_file(_staged(storage), SHA)
    _age(storage.path(SHA), 1_000)

    detached = storage.detach(SHA)

    assert list(storage.stale_temp_files(older_than=2_000)) == []
    assert detached is not None
    assert detached.stat().st_mtime > 2_000


def test_detach_of_a_missing_blob_is_none(storage):
    assert storage.detach(SHA) is None


def test_open_reads_the_blob(storage):
    storage.save_file(_staged(storage), SHA)

    with storage.open(SHA) as fh:
        assert fh.read() == b"hello"


def test_delete_removes_the_blob_and_is_idempotent(storage):
    storage.save_file(_staged(storage), SHA)

    storage.delete(SHA)
    storage.delete(SHA)

    assert not storage.exists(SHA)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ab", "Z" * 64, SHA.upper()])
def test_rejects_anything_but_a_sha256_hex_digest(storage, bad):
    with pytest.raises(ValueError, match="sha256"):
        storage.path(bad)


def test_temp_paths_are_unique_and_inside_storage(storage, tmp_path):
    first, second = storage.temp_path(".png"), storage.temp_path(".png")

    assert first != second
    assert first.suffix == ".png"
    assert first.parent.is_dir()
    assert (tmp_path / "store") in first.parents


def test_work_dir_is_created_per_job(storage, tmp_path):
    work = storage.work_dir("conv1")

    assert work.is_dir()
    assert work == tmp_path / "store" / "work" / "conv1"


def test_work_dir_rejects_path_separators(storage):
    with pytest.raises(ValueError, match="name"):
        storage.work_dir("../escape")


def test_free_space_is_positive(storage):
    assert storage.free_space() > 0


def test_sha256_file(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(b"hello")

    assert sha256_file(path) == SHA


def _age(path, seconds):
    os.utime(path, (seconds, seconds))


def test_blob_paths_lists_each_blob_with_its_mtime(storage):
    other = hashlib.sha256(b"other").hexdigest()
    storage.save_file(_staged(storage), SHA)
    storage.save_file(_staged(storage, b"other"), other)
    _age(storage.path(SHA), 1_000)

    blobs = dict(storage.blob_paths())

    assert set(blobs) == {SHA, other}
    assert blobs[SHA] == 1_000


def test_blob_paths_skips_files_that_are_not_blobs(storage):
    storage.save_file(_staged(storage), SHA)
    (storage.path(SHA).parent / "notes.txt").write_text("x")

    assert [sha for sha, _ in storage.blob_paths()] == [SHA]


def test_blob_paths_of_an_empty_storage_is_empty(storage):
    assert list(storage.blob_paths()) == []


def test_work_dirs_lists_names_with_their_mtime(storage):
    work = storage.work_dir("conv1")
    _age(work, 2_000)

    assert list(storage.work_dirs()) == [("conv1", 2_000)]


def test_remove_work_dir_deletes_it_with_its_contents(storage):
    work = storage.work_dir("conv1")
    (work / "out.png").write_bytes(b"x")

    storage.remove_work_dir("conv1")
    storage.remove_work_dir("conv1")

    assert not work.exists()


def test_remove_work_dir_rejects_path_separators(storage):
    with pytest.raises(ValueError, match="name"):
        storage.remove_work_dir("../escape")


def test_stale_temp_files_are_the_ones_older_than_the_cutoff(storage):
    old, fresh = storage.temp_path(), storage.temp_path()
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    _age(old, 1_000)
    _age(fresh, 3_000)

    assert list(storage.stale_temp_files(older_than=2_000)) == [old]


def test_stale_temp_files_of_an_empty_storage_is_empty(storage):
    assert list(storage.stale_temp_files(older_than=2_000)) == []
