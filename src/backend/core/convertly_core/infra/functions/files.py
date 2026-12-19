"""The functions that take and release file references (``lua/files/``), and their arguments.

A file reference is taken by one helper (``take_file``: the record, its indexes, the blob's
``refs`` and the owner's storage quota) and released by one function (`RELEASE_FILE`), so every
service keeps ``file:{id}``, its index entries and ``blob:{sha256}.refs`` consistent: the API's
upload (`CREATE_UPLOAD`), the unpacking worker's zip entries (`TAKE_UPLOAD`) and the worker's
result (`convertly_core.infra.functions.conversions.SUCCEED`) all take files through it. The
scheduler deletes a blob from disk only after its ``claim_orphan`` claimed it.
"""

from enum import IntEnum
from typing import TYPE_CHECKING, Any, Final

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.common import Key, flatten, pack

if TYPE_CHECKING:
    from convertly_core.infra.functions.loader import Args
    from convertly_core.infra.records import FileRecord


class TakeUploadOutcome(IntEnum):
    """What `TAKE_UPLOAD` did; the values are the codes ``take_upload`` returns."""

    NOT_UNPACKING = -2
    OVER_QUOTA = -1
    EXISTS = 0
    TAKEN = 1


class ReleaseOutcome(IntEnum):
    """What `RELEASE_FILE` did; the values are the codes ``release_file`` returns."""

    PINNED = -1  # a conversion, or a zip batch still unpacking it, uses the file
    GONE = 0  # gone, or not the owner's
    RELEASED = 1


def take_file_node(record: FileRecord) -> dict[str, object]:
    """The named node the functions that take `record` read (``take_file``): keys and data."""
    return {
        "file": Key(keys.file(record.id)),
        "files_owner": Key(keys.files_owner(record.owner)),
        "blob": Key(keys.blob(record.sha256)),
        "files_expiry": Key(keys.FILES_EXPIRY),
        "blobs_orphan": Key(keys.BLOBS_ORPHAN),
        "quota": Key(keys.quota(record.owner)),
        "id": record.id,
        "created_at": str(record.created_at),
        "expires_at": str(record.expires_at),
        "sha256": record.sha256,
        "size": str(record.size),
        "fields": flatten(record.to_hash()),
    }


def create_upload_args(record: FileRecord, *, quota: int) -> Args:
    """``(KEYS, ARGV)`` for `CREATE_UPLOAD`: take `record` within `quota` bytes, or find its twin."""
    return pack(
        {
            "limit": str(quota),
            "hash": Key(keys.files_hash(record.owner, record.sha256)),
            "file": take_file_node(record),
        }
    )


def _upload_id(reply: Any) -> str | None:
    """`CREATE_UPLOAD`'s reply: the stored or found file's id, None over the quota (-1)."""
    return None if reply == -1 else str(reply)


def release_file_args(
    file_id: str,
    *,
    owner: str | None,
    sha256: str,
    now: int,
    file_owner: str | None = None,
) -> Args:
    """``(KEYS, ARGV)`` for `RELEASE_FILE`.

    Args:
        file_id: The file to release.
        owner: Release only if the file belongs to this owner; None skips the check (the
            scheduler's expiry sweep).
        sha256: The file's blob.
        now: Epoch milliseconds, the score in ``blobs:orphan``.
        file_owner: Whose indexes and storage quota hold the file, for the key names. Defaults
            to `owner`; the scheduler, which has no `owner`, passes the record's owner.

    Raises:
        ValueError: Neither `owner` nor `file_owner` is given.
    """
    index_owner = file_owner if file_owner is not None else owner
    if index_owner is None:
        raise ValueError("release_file_args needs an owner or a file_owner to name the indexes")
    return pack(
        {
            "id": file_id,
            "owner": owner or "",
            "now": str(now),
            "sha256": sha256,
            "file": Key(keys.file(file_id)),
            "pins": Key(keys.file_pins(file_id)),
            "unpacking": Key(keys.file_unpacking(file_id)),
            "files_expiry": Key(keys.FILES_EXPIRY),
            "files_owner": Key(keys.files_owner(index_owner)),
            "files_hash": Key(keys.files_hash(index_owner, sha256)),
            "blob": Key(keys.blob(sha256)),
            "blobs_orphan": Key(keys.BLOBS_ORPHAN),
            "quota": Key(keys.quota(index_owner)),
        }
    )


def take_upload_args(record: FileRecord, *, index: int, quota: int) -> Args:
    """``(KEYS, ARGV)`` for `TAKE_UPLOAD`: take `record`, entry `index` of its batch's zip.

    Taken unless its id exists, within `quota` bytes, while ``record.batch`` still unpacks.

    Raises:
        ValueError: `record` belongs to no batch.
    """
    if record.batch is None:
        raise ValueError(f"File {record.id} belongs to no batch to record its extraction in")
    return pack(
        {
            "limit": str(quota),
            "index": str(index),
            "batch": Key(keys.batch(record.batch)),
            "file": take_file_node(record),
        }
    )


# The API's upload: the new or the existing file's id, None over the storage quota.
CREATE_UPLOAD: Final = LIBRARY.function("create_upload", args=create_upload_args, result=_upload_id)

# Release a file reference (and its size from the owner's storage quota).
RELEASE_FILE: Final = LIBRARY.function(
    "release_file", args=release_file_args, result=ReleaseOutcome
)

# Take a zip entry's file under its derived id, within the storage quota, while its batch
# unpacks, recording how far the batch extracted.
TAKE_UPLOAD: Final = LIBRARY.function(
    "take_upload", args=take_upload_args, result=TakeUploadOutcome
)
