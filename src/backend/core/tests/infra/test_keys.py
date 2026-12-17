from convertly_core.infra import keys


def test_key_names_match_the_redis_key_map():
    assert keys.session("o") == "session:o"
    assert keys.file("f") == "file:f"
    assert keys.file_pins("f") == "file:f:pins"
    assert keys.files_owner("o") == "files:owner:o"
    assert keys.files_hash("o", "h") == "files:hash:o:h"
    assert keys.FILES_EXPIRY == "files:expiry"
    assert keys.blob("h") == "blob:h"
    assert keys.BLOBS_ORPHAN == "blobs:orphan"
    assert keys.conv("c") == "conv:c"
    assert keys.conv_events("c") == "conv:c:events"
    assert keys.session_events("o") == "session:o:events"
    assert keys.convs_owner("o") == "convs:owner:o"
    assert keys.worker("w") == "worker:w"
    assert keys.WORKER_PATTERN == "worker:*"
    assert keys.BLOB_PATTERN == "blob:*"
    assert keys.QUEUE_FAST == "queue:fast"
    assert keys.queue_stream("slow") == "queue:slow"
    assert keys.queue_stream("fast") == keys.QUEUE_FAST


def test_batch_keys():
    assert keys.batch("b1") == "batch:b1"
    assert keys.batch_items("b1") == "batch:b1:items"
    assert keys.batch_held("b1") == "batch:b1:held"
    assert keys.batch_events("b1") == "batch:b1:events"
    assert keys.batches_owner("o") == "batches:owner:o"
    assert keys.BATCHES_OPEN == "batches:open"
