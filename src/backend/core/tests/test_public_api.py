import subprocess
import sys
from importlib import metadata

import convertly_core


def test_exports():
    from convertly_core import (  # noqa: F401
        ConversionFailedError,
        ConversionPlan,
        ConversionResult,
        Converter,
        ConvertlyError,
        InvalidOptionsError,
        Job,
        Progress,
        ProgressCallback,
        ToolTimeoutError,
        UnsupportedConversionError,
        convert,
        plan_conversion,
        register,
        run_job,
        run_tool,
    )

    assert convertly_core.__version__ == metadata.version("convertly-core")


def test_import_is_light():
    code = (
        "import sys, convertly_core;"
        "bad = {'PIL', 'fastapi', 'click', 'taskiq', 'redis'} & set(sys.modules);"
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
