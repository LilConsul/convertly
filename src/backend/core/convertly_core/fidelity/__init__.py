"""Checks of how faithfully text extracted from a PDF matches it. Estimates, not guarantees."""

from convertly_core.fidelity.report import count_images, count_tables, fidelity_report
from convertly_core.fidelity.text import order_kept, text_match, words

__all__ = ["count_images", "count_tables", "fidelity_report", "order_kept", "text_match", "words"]
