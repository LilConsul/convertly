"""Markup and word-processing conversions through Pandoc."""

from html import escape
from typing import TYPE_CHECKING, Final, Literal, override

from pydantic import Field

from convertly_core.errors import MissingToolError
from convertly_core.formats import FORMATS
from convertly_core.formats.detection import decode_text
from convertly_core.framework import Converter, register, run_tool
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import choice_labels, only_for
from convertly_core.framework.requirements import PANDOC

if TYPE_CHECKING:
    from pathlib import Path

_MEDIA_LINK_TARGETS: Final = frozenset({"adoc", "html", "md", "mediawiki", "org", "rst", "tex"})
_FORMAT_NAMES: Final = {"adoc": "asciidoc", "tex": "latex", "txt": "plain"}


@register
class PandocConverter(Converter):
    """Convert markup and documents with Pandoc."""

    name = "pandoc"
    label = "Pandoc"
    sources = frozenset(
        {
            "md",
            "html",
            "docx",
            "odt",
            "rtf",
            "epub",
            "rst",
            "tex",
            "org",
            "ipynb",
            "mediawiki",
            "txt",
            "fb2",
        }
    )
    targets = sources | {"adoc", "pptx"}
    skip_pairs = frozenset((source, source) for source in sources)
    requires = (PANDOC,)

    standalone: bool = Field(default=True, json_schema_extra=only_for("html"))
    """Include the HTML document header and footer."""

    toc: bool = False
    """Include a table of contents when supported by the output format."""

    markdown_flavor: Literal["gfm", "commonmark"] = Field(
        default="gfm",
        json_schema_extra=choice_labels(
            {"gfm": "GitHub Flavored Markdown", "commonmark": "CommonMark"}
        ),
    )
    """Markdown dialect to use when reading or writing Markdown."""

    extract_media: bool = True
    """Bundle DOCX or EPUB media in a ZIP when the output links to separate media files."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        found = PANDOC.locate()
        if found is None:
            raise MissingToolError(PANDOC.missing_reason() or "Pandoc executable disappeared")

        reader = self._format_name(source)
        if source == "txt":
            # Pandoc has a plain-text writer. Use escaped HTML paragraphs to read literal text.
            text = decode_text(src.read_bytes())
            src = work_dir / "input.html"
            src.write_text(
                "\n".join(f"<p>{escape(line)}</p>" for line in text.splitlines()), encoding="utf-8"
            )
            reader = "html"

        out = work_dir / f"out.{FORMATS[target].saved_as}"
        args = [
            "--sandbox",
            f"--from={reader}",
            f"--to={self._format_name(target)}",
            f"--output={out.name}",
        ]
        if self.toc:
            args.append("--toc")
        standalone = self.standalone if target == "html" else self.toc or target == "rtf"
        if standalone:
            args.append("--standalone")
        extract = (
            self.extract_media and source in {"docx", "epub"} and target in _MEDIA_LINK_TARGETS
        )
        if extract:
            args.append("--extract-media=media")

        run_tool([found.path, *args, "--", src.absolute()], cwd=work_dir)
        files = [out]
        if extract:
            files.extend(sorted(path for path in (work_dir / "media").rglob("*") if path.is_file()))
        return ConverterOutput(files=files)

    def _format_name(self, name: str) -> str:
        return self.markdown_flavor if name == "md" else _FORMAT_NAMES.get(name, name)
