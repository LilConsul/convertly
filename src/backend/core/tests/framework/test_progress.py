import pytest

from convertly_core.framework.progress import Progress


def test_progress_holds_fraction_and_stage():
    p = Progress(0.5, "encode")
    assert (p.fraction, p.stage) == (0.5, "encode")


@pytest.mark.parametrize("fraction", [-0.1, 1.01])
def test_fraction_outside_unit_interval_rejected(fraction):
    with pytest.raises(ValueError, match="fraction"):
        Progress(fraction, "x")


def test_progress_is_frozen():
    p = Progress(0.0, "start")
    with pytest.raises(AttributeError):
        p.stage = "other"  # ty: ignore[invalid-assignment]
