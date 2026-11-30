"""What converters hand back to the engine, and what the engine hands back to callers."""

from pathlib import Path

from pydantic import BaseModel, Field


class ConverterOutput(BaseModel):
    """What a converter produced in its work directory.

    Attributes:
        files: Produced files; at least one. Several are zipped by the engine.
    """

    files: list[Path] = Field(min_length=1)


class ConversionResult(BaseModel):
    """What callers get back from `convert()`.

    Attributes:
        output: The single file to hand back (a zip when several files were produced).
        files: Members of the zip; omitted from dumps when empty.
        source_format: Detected source format.
        target_format: Canonical target format.
        converter: Name of the converter used.
    """

    output: Path
    files: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    source_format: str
    target_format: str
    converter: str

    def summary(self) -> str:
        """One line for the CLI, e.g. "png -> photo.jpg (image)"."""
        line = f"{self.source_format} -> {self.output.name} ({self.converter})"
        if self.files:
            line += f", {len(self.files)} files zipped"
        return line
