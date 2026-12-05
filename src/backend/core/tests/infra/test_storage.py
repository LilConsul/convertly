import hashlib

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


def test_blobs_are_content_addressed(storage, tmp_path):
    storage.save_file(_staged(storage), SHA)

    assert storage.path(SHA) == tmp_path / "store" / "blobs" / SHA[:2] / SHA[2:4] / SHA
    assert storage.path(SHA).read_bytes() == b"hello"
    assert storage.exists(SHA)


def test_save_moves_the_staged_file(storage):
    staged = _staged(storage)

    storage.save_file(staged, SHA)

    assert not staged.exists()


def test_saving_existing_content_keeps_one_blob_and_drops_the_staged_file(storage):
    storage.save_file(_staged(storage), SHA)
    staged = _staged(storage)

    storage.save_file(staged, SHA)

    assert not staged.exists()
    assert storage.path(SHA).read_bytes() == b"hello"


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
