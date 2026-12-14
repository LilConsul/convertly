"""What converters hand back to the engine, and what the engine hands back to callers."""

from pathlib import Path
from typing import Literal

from pydantic import MISSING, BaseModel, ByteSize, Field, computed_field

from convertly_core.sizes import human_size, percent_text


class WebpReport(BaseModel):
    """What the WebP optimizer found: how much it saved and how close the result looks."""

    kind: Literal["webp"] = Field(
        default="webp",
        description="Which report this is; the tag that tells reports apart once there are several.",
    )
    original_size: ByteSize = Field(description="Size of the input, in bytes.")
    new_size: ByteSize = Field(description="Size of the WebP, in bytes.")
    mode: Literal["lossy", "lossless"] = Field(
        description="`lossy` or `lossless`, whichever came out smaller."
    )
    quality: int | MISSING = Field(
        default=MISSING, description="The lossy quality chosen; left out for lossless."
    )
    ssim: float = Field(description="Similarity of the result to the input, 0 to 1.")

    @computed_field
    @property
    def saved_percent(self) -> float:
        """Share of the input saved; negative when the result is bigger, 0 for an empty input."""
        if self.original_size == 0:
            return 0.0
        return round((1 - self.new_size / self.original_size) * 100, 1)

    def describe(self) -> str:
        """One phrase for the result line: "lossy, quality 78, SSIM 0.973"."""
        if self.quality is MISSING:
            return f"{self.mode}, SSIM {self.ssim:.3f}"
        return f"{self.mode}, quality {self.quality}, SSIM {self.ssim:.3f}"


Report = WebpReport
"""Any converter report. A plain alias while there is one kind: pydantic rejects a discriminator
on a single type. The next report turns it into a union discriminated by ``kind``."""


class ConverterOutput(BaseModel):
    """What a converter produced in its work directory.

    Attributes:
        files: Produced files; at least one. Several are zipped by the engine.
        report: What the converter found out about its work, if it reports anything.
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
        report: The converter's report; omitted from dumps when there is none.
    """

    output: Path
    files: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    source_format: str
    target_format: str
    converter: str
    report: Report | None = Field(default=None, exclude_if=lambda v: v is None)

    def summary(self) -> str:
        """One line for the CLI, e.g. "png -> photo.jpg (image)".

        A result with a report adds the sizes and the report, e.g.
        "jpg -> photo.webp (webp), 1.2 MB -> 410 kB (-66%), lossy, quality 78, SSIM 0.973".
        """
        line = f"{self.source_format} -> {self.output.name} ({self.converter})"
        if self.files:
            line += f", {len(self.files)} files zipped"
        if (report := self.report) is not None:
            line += (
                f", {human_size(report.original_size)} -> {human_size(report.new_size)}"
                f" ({percent_text(-report.saved_percent)}), {report.describe()}"
            )
        return line
