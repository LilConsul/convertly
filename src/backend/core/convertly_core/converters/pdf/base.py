"""Shared PDF opening and validation."""

from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator, ConfigDict, Field, SecretStr
from pydantic.json_schema import SkipJsonSchema

from convertly_core.errors import (
    InvalidInputError,
    PasswordRequired,
    WrongPassword,
)
from convertly_core.framework.converter import Converter
from convertly_core.framework.requirements import Module

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from pikepdf import Pdf


def _validate_password(value: SecretStr) -> SecretStr:
    try:
        value.get_secret_value().encode()
    except UnicodeEncodeError:
        raise ValueError("The PDF password must be valid Unicode.") from None
    return value


Password = Annotated[SecretStr, AfterValidator(_validate_password)]


class PdfConverter(Converter):
    """Base for converters that read PDFs."""

    model_config = ConfigDict(hide_input_in_errors=True)

    sources = frozenset({"pdf"})
    requires = (Module("pikepdf", extra="pdf"),)

    # The CLI prompts on demand. Generated option lists only describe public controls.
    password: SkipJsonSchema[Password | None] = Field(default=None, exclude=True)
    """Password for opening an encrypted PDF. Leave blank if the PDF opens without one."""

    @contextmanager
    def open_pdf(self, src: Path) -> Generator[Pdf]:
        """Open the input for reading and close it when the caller finishes."""
        from pikepdf import PasswordError, Pdf, PdfError

        password = "" if self.password is None else self.password.get_secret_value()
        # QPDF truncates a supplied password at the first NUL.
        if "\0" in password:
            raise WrongPassword("The password could not open this PDF.")
        try:
            pdf = Pdf.open(src, password=password)
        except PasswordError:
            if self.password is None:
                error = PasswordRequired("This PDF requires a password.")
            else:
                error = WrongPassword("The password could not open this PDF.")
        except PdfError, OSError, UnicodeError:
            error = InvalidInputError("Cannot read this PDF.")
        else:
            with pdf:
                yield pdf
            return
        # Library errors stay out of public errors and tracebacks.
        raise error
