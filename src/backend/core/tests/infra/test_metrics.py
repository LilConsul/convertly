from convertly_core.infra import keys, metrics
from convertly_core.infra.functions.common import Key
from convertly_core.infra.metrics import MetricName


def test_metric_keys_follow_the_key_map():
    assert keys.metrics("conversions") == "metrics:conversions"


def test_field_joins_labels_and_split_field_reads_them_back():
    assert metrics.field("png", "fast") == "png|fast"
    assert metrics.split_field("png|fast|1000") == ["png", "fast", "1000"]


def test_buckets_increase_strictly():
    for buckets in (metrics.WAIT_BUCKETS_MS, metrics.RUN_BUCKETS_MS):
        assert list(buckets) == sorted(set(buckets))
    assert metrics.WAIT_BUCKETS_MS[0] == 100
    assert metrics.WAIT_BUCKETS_MS[-1] == 3_600_000
    assert metrics.RUN_BUCKETS_MS[-1] == 900_000


def test_metrics_node_names_every_hash_and_carries_the_buckets():
    node = metrics.metrics_node()

    for name in MetricName:
        assert node[name.value] == Key(keys.metrics(name.value))
        assert isinstance(node[name.value], Key)
    assert node["wait_buckets"] == [str(b) for b in metrics.WAIT_BUCKETS_MS]
    assert node["run_buckets"] == [str(b) for b in metrics.RUN_BUCKETS_MS]
    assert node["weight"] == str(metrics.EWMA_WEIGHT)
