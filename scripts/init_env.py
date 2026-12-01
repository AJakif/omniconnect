"""Create .env from .env.example with freshly generated secrets (stdlib only).

    python scripts/init_env.py
"""

import base64
import os
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target, template = root / ".env", root / ".env.example"

if target.exists():
    sys.exit(".env already exists; not overwriting it.")

# A Fernet key is 32 random bytes, urlsafe-base64 encoded.
generated = {
    "OMNICONNECT_API_KEY": secrets.token_urlsafe(32),
    "OMNICONNECT_ENCRYPTION_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
}
lines = []
for line in template.read_text(encoding="utf-8").splitlines():
    key = line.split("=", 1)[0]
    lines.append(f"{key}={generated[key]}" if key in generated else line)
target.write_text("\n".join(lines) + "\n", encoding="utf-8")
try:
    target.chmod(0o600)
except OSError:
    pass
print(f"Wrote {target}. Now add your Google and/or Microsoft client id + secret to it.")
print("Back up OMNICONNECT_ENCRYPTION_KEY: stored tokens cannot be decrypted without it.")
