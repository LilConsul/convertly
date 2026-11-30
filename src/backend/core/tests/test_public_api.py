import subprocess
import sys

import convertly_core


def test_exports():
    from convertly_core import (  # noqa: F401
        ConversionFailed,
        ConversionResult,
        Converter,
        ConvertlyError,
        InvalidOptions,
        Job,
        UnsupportedConversion,
        convert,
        register,
        run_job,
    )

    assert convertly_core.__version__ == "0.1.0"


def test_import_is_light():
    code = (
        "import sys, convertly_core;"
        "bad = {'PIL', 'fastapi', 'click'} & set(sys.modules);"
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
