"""The PDF password option, its errors and page selection, shared by every PDF reader."""

from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator, ConfigDict, Field, SecretStr

from convertly_core.errors import (
    ErrorDetail,
    InvalidInputError,
    InvalidOptionsError,
    PasswordRequired,
    WrongPassword,
)
from convertly_core.framework.converter import Converter

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.options import PageRange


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

    password: Password | None = Field(default=None, exclude=True)
    """Password for opening an encrypted PDF. Leave blank if the PDF opens without one."""

    def _password_value(self) -> str:
        password = "" if self.password is None else self.password.get_secret_value()
        # QPDF and PDFium truncate a supplied password at the first NUL.
        if "\0" in password:
            raise WrongPassword("The password could not open this PDF.")
        return password

    def _password_error(self) -> PasswordRequired | WrongPassword:
        if self.password is None:
            return PasswordRequired("This PDF requires a password.")
        return WrongPassword("The password could not open this PDF.")


def select_pages(pages: PageRange | None, count: int) -> Sequence[int]:
    """The one-based page numbers `pages` selects from a PDF of `count` pages, without repeats."""
    if not count:
        raise InvalidInputError("This PDF has no pages.")
    if pages is None:
        return range(1, count + 1)
    if any(end > count for _, end in pages):
        message = f"Page numbers must be between 1 and {count}."
        raise InvalidOptionsError(
            message, errors=[ErrorDetail(loc=("pages",), msg=message, type="value_error")]
        )
    return list(dict.fromkeys(n for start, end in pages for n in range(start, end + 1)))
