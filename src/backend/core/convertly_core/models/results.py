"""What converters hand back to the engine, and what the engine hands back to callers."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import MISSING, BaseModel, ByteSize, Field, computed_field


class WebpReport(BaseModel):
    """Result of the WebP optimizer's search.

    Attributes:
        kind: Discriminator, always ``"webp"``.
        original_size: Input size in bytes.
        new_size: Output size in bytes.
        mode: Whether the lossy or the lossless encode won.
        quality: Quality chosen; absent from dumps for lossless output.
        ssim: Similarity of the output to the original (1 = identical).
    """

    kind: Literal["webp"] = "webp"
    original_size: ByteSize
    new_size: ByteSize
    mode: Literal["lossy", "lossless"]
    quality: int | MISSING = MISSING
    ssim: float

    @computed_field
    @property
    def saved_percent(self) -> float:
        """Size saved, in percent of the original (0.0 for an empty original)."""
        if not self.original_size:
            return 0.0
        return round(100 * (1 - self.new_size / self.original_size), 1)

    def summary(self) -> str:
        """One line for the CLI, e.g. "1.0KB -> 250B, saved 75.0% (lossy q80, SSIM 0.980)"."""
        how = self.mode if self.quality is MISSING else f"{self.mode} q{self.quality}"
        return (
            f"{self.original_size.human_readable()} -> {self.new_size.human_readable()}, "
            f"saved {self.saved_percent}% ({how}, SSIM {self.ssim:.3f})"
        )


class FidelityReport(BaseModel):
    """How closely a PDF -> Markdown conversion matches the original. An estimate.

    Attributes:
        kind: Discriminator, always ``"fidelity"``.
        text_match: Text similarity, 0 to 1.
        structure: Per element, (count in source, count in result), e.g.
            ``{"tables": (5, 4)}``.
        order_ok: Whether text appears in the same order.
        warnings: Human-readable problems found.
        disclaimer: Reminder that this is not a guarantee.
    """

    kind: Literal["fidelity"] = "fidelity"
    text_match: float
    structure: dict[str, tuple[int, int]]
    order_ok: bool
    warnings: list[str]
    disclaimer: str = "Similarity estimate, not a guarantee."

    def summary(self) -> str:
        """One line for the CLI, e.g. "text match 96%, order OK, 1 table not detected"."""
        parts = [f"text match {self.text_match:.0%}", "order OK" if self.order_ok else "order off"]
        parts += self.warnings
        return ", ".join(parts) + f" ({self.disclaimer})"


Report = Annotated[WebpReport | FidelityReport, Field(discriminator="kind")]


class ConverterOutput(BaseModel):
    """What a converter produced in its work directory.

    Attributes:
        files: Produced files; at least one. Several are zipped by the engine.
        report: Optional report (WebP savings, PDF fidelity).
    """

    files: list[Path] = Field(min_length=1)
    report: Report | None = None


class ConversionResult(BaseModel):
    """What callers get back from `convert()`.

    Attributes:
        output: The single file to hand back (a zip when several files were produced).
        files: Members of the zip; omitted from dumps when empty.
        source_format: Detected source format.
        target_format: Canonical target format.
        converter: Name of the converter used.
        report: Optional report from the converter.
    """

    output: Path
    files: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    source_format: str
    target_format: str
    converter: str
    report: Report | None = None

    def summary(self) -> str:
        """One line for the CLI, e.g. "png -> photo.jpg (image)"."""
        line = f"{self.source_format} -> {self.output.name} ({self.converter})"
        if self.files:
            line += f", {len(self.files)} files zipped"
        if self.report is not None:
            line += f": {self.report.summary()}"
        return line
