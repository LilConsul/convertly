"""The API's own Redis Functions: the library `API` (``convertly_api``, ``lua/api.lua``).

The API loads it together with the shared `convertly_core.infra.scripts.STATE` at startup and runs
each constant through `convertly_core.infra.functions.call`; ``api.lua`` documents each function's
``KEYS``, ``ARGV`` and return value. Only the API calls these and they use no shared helper, so
they live here and not in the core.
"""

from typing import Final

from convertly_core.infra.functions import read_library

API: Final = read_library("convertly_api", "api.lua")

# Renew a session if it exists: 1 renewed, 0 gone.
TOUCH: Final = API.function("touch")

# Count one request against every bucket: {count, pttl, ...} in the order of KEYS.
RATE_LIMIT: Final = API.function("rate_limit")

# Claim an idempotency key: {outcome, conv_id}.
CLAIM_IDEMPOTENCY: Final = API.function("claim_idempotency")

# Mark a claimed idempotency key done with its conversion.
COMPLETE_IDEMPOTENCY: Final = API.function("complete_idempotency")
