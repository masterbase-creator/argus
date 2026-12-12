"""Argus: the all-seeing assistant that runs on Claude Code, any LLM API, or a local model.

Licensed under the GNU Affero General Public License v3.0 (see LICENSE).
"""

import os

# LiteLLM otherwise downloads its model price list from the internet on import, from a background thread.
# Argus makes no requests you didn't ask for, so it uses the list bundled with LiteLLM.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

__version__ = "0.4.1"
