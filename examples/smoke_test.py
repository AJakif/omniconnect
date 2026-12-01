"""Check your OAuth setup against the REAL provider, using only the SDK (read-only calls).

    pip install ./sdk/python
    export OMNICONNECT_API_KEY=...                 # from your .env
    python examples/smoke_test.py google alice     # or: microsoft alice

If the user has not connected yet it prints the connect URL; open it in a browser, approve,
then run it again. It prints counts and truncated metadata, never message bodies.
"""

import os
import sys

from omniconnect import NotConnected, OmniConnect, OmniConnectError

provider = sys.argv[1] if len(sys.argv) > 1 else "google"
user = sys.argv[2] if len(sys.argv) > 2 else "smoke-test-user"
key = os.environ.get("OMNICONNECT_API_KEY")
if not key:
    sys.exit("Set OMNICONNECT_API_KEY (it is in your .env).")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

oc = OmniConnect(os.environ.get("OMNICONNECT_URL", "http://localhost:8080"), key)


def step(name, fn):
    try:
        out = fn()
        print(f"PASS  {name}: {out}")
        return True
    except OmniConnectError as exc:
        print(f"FAIL  {name}: {exc}")
        return False


if not oc.is_connected(provider, user):
    print(f"{user!r} is not connected to {provider}. Open this URL in a browser and approve:\n")
    print(oc.connect_url(provider, user))
    sys.exit(2)

results = []
mail, files = oc.mail(provider, user), oc.files(provider, user)

page = {}
results.append(step("mail.search", lambda: page.update(p=mail.search("", limit=3)) or f"{len(page['p'].items)} messages"))
if page.get("p") and page["p"].items:
    first = page["p"].items[0]
    results.append(step("mail.read", lambda: f"body_text={'yes' if mail.read(first.id).body_text else 'no'}"))
results.append(step("files.list", lambda: f"{len(files.list(page_size=5).items)} entries"))
results.append(step("mail pagination", lambda: "token present" if mail.search("", limit=1).next_page_token else "no further pages"))

print("\nAll steps passed." if all(results) else "\nSome steps failed; see docs/oauth-setup.md#troubleshooting.")
sys.exit(0 if all(results) else 1)
