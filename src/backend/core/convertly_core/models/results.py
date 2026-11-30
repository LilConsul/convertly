"""What converters hand back to the engine, and what the engine hands back to callers."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import MISSING, BaseModel, ByteSize, Field, computed_field


class WebpReport(BaseModel):
    kind: Literal["webp"] = "webp"
    original_size: ByteSize
    new_size: ByteSize
    mode: Literal["lossy", "lossless"]
    quality: int | MISSING = MISSING
    """Absent for lossless output."""
    ssim: float

    @computed_field
    @property
    def saved_percent(self) -> float:
        if not self.original_size:
            return 0.0
        return round(100 * (1 - self.new_size / self.original_size), 1)

    def summary(self) -> str:
        how = self.mode if self.quality is MISSING else f"{self.mode} q{self.quality}"
        return (
            f"{self.original_size.human_readable()} -> {self.new_size.human_readable()}, "
            f"saved {self.saved_percent}% ({how}, SSIM {self.ssim:.3f})"
        )


class FidelityReport(BaseModel):
    kind: Literal["fidelity"] = "fidelity"
    text_match: float
    structure: dict[str, tuple[int, int]]
    """Per element, (count in source, count in result), e.g. {"tables": (5, 4)}."""
    order_ok: bool
    warnings: list[str]
    disclaimer: str = "Similarity estimate, not a guarantee."

    def summary(self) -> str:
        parts = [f"text match {self.text_match:.0%}", "order OK" if self.order_ok else "order off"]
        parts += self.warnings
        return ", ".join(parts) + f" ({self.disclaimer})"


Report = Annotated[WebpReport | FidelityReport, Field(discriminator="kind")]


class ConverterOutput(BaseModel):
    """What a converter produced in its work directory."""

    files: list[Path] = Field(min_length=1)
    report: Report | None = None


class ConversionResult(BaseModel):
    """What callers get back from `convert()`."""

    output: Path
    """The single file to hand back (a zip when the converter produced several)."""
    files: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    """Members of the zip, if any."""
    source_format: str
    target_format: str
    converter: str
    report: Report | None = None

    def summary(self) -> str:
        line = f"{self.source_format} -> {self.output.name} ({self.converter})"
        if self.files:
            line += f", {len(self.files)} files zipped"
        if self.report is not None:
            line += f": {self.report.summary()}"
        return line
