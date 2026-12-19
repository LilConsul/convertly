"""The PDF password option and its errors, shared by every PDF reader whatever its library."""

from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field, SecretStr

from convertly_core.errors import PasswordRequired, WrongPassword
from convertly_core.framework.converter import Converter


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
