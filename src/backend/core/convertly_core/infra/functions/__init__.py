"""The Redis Functions library every service loads: `LIBRARY`, from the ``lua/`` folder here.

``lua/`` holds one folder per group (`GROUPS`), each with its ``helpers.lua`` (the ``local
function`` declarations its functions share) and one file per function; the loader (`loader`) joins them
into the library, helpers first, in the order of `GROUPS`. The Python side matches: one module
per group names the group's functions and builds their arguments (`files`, `conversions`,
`batches`; `common` and `events` hold what they share). The API's own functions (``lua/api/``)
are named in `convertly_api.functions`, the scheduler's (``lua/scheduler/``) in
`convertly_scheduler.functions`: they live in this one library too, so every service loads the
same text, once.

Every key a function touches is passed in ``KEYS``, and its names and data in one JSON tree in
``ARGV[1]`` (`common.pack` builds both, the Lua reads them with ``args(KEYS, ARGV)``), so a
function reads ``a.conv.key``, never ``KEYS[n]``; each function's file documents its tree and
reply. What the keys hold is in ``docs/info/redis-keys.md``.
"""

from typing import Final

from convertly_core.infra.functions.loader import read_library

# The group folders of ``lua/``, in the order their helpers are joined: a helper may call those
# of earlier groups.
GROUPS: Final = ("common", "events", "files", "conversions", "batches", "api", "scheduler")

# The one library: ``convertly_<hash>``.
LIBRARY: Final = read_library("convertly_core.infra.functions", "convertly", GROUPS)
