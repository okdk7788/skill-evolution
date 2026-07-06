#!/bin/bash
# Stop hook — record success/failure outcomes for learned skills used this
# session. Delegates to capture_outcome.py, which is a PURE RECORDER (prints
# nothing, holds no opinion on the Stop decision) so it can never interfere with
# the self-improving-skills plugin's own Stop nudge. Fails safe to a clean no-op
# on ANY error so a broken recorder can never wedge a session.
set -uo pipefail

python3 "${CLAUDE_PLUGIN_ROOT}/scripts/capture_outcome.py" >/dev/null 2>&1 || true
exit 0
