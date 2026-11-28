import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

import tempfile  # noqa: E402

# never touch the real keychain / data dir from tests (must run before server.core is imported)
os.environ["TVWS_SECRETS"] = "file"
os.environ.setdefault("TVWS_E2E_DATA_DIR", os.environ.get("TVWS_DATA_DIR", ""))  # e2e looks up the real launch.json
os.environ["TVWS_DATA_DIR"] = tempfile.mkdtemp(prefix="tvws-test-")
for _k in ("TV_SESSIONID", "TV_SESSIONID_SIGN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DISCORD_WEBHOOK_URL"):
    os.environ.pop(_k, None)
