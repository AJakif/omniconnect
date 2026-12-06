"""A1 throwaway probe, Gmail / Google Workspace half. NOT product code. Stdlib only.

Reuses helpers and seed cases from probe.py (same folder). Tokens and output: .state/ (git-ignored).
Use throwaway test mailboxes only: `seed` inserts messages.

One-time: add this redirect URI to the existing Google OAuth client (Web application):
    http://localhost:8765/callback
Client id/secret come from .env (OMNICONNECT_GOOGLE_CLIENT_ID / _SECRET).

    python scripts/a1_probe/gmail_probe.py auth LABEL identity|seed
    python scripts/a1_probe/gmail_probe.py identity LABEL
    python scripts/a1_probe/gmail_probe.py seed LABEL --target customer@example.test \
        --since 2026-11-01T00:00:00Z --until 2026-11-15T00:00:00Z [--bulk 600]
    python scripts/a1_probe/gmail_probe.py lookup LABEL
LABEL names the account type, e.g. gmail or workspace.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from probe import SENTINEL, STATE, build_cases, env, http, jwt_claims, parse

API = "https://gmail.googleapis.com/gmail/v1/users/me"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REDIRECT = "http://localhost:8765/callback"
SCOPESETS = {
    "identity": "openid email https://www.googleapis.com/auth/gmail.readonly",  # what the product asks for
    "seed": "openid email https://www.googleapis.com/auth/gmail.insert https://www.googleapis.com/auth/gmail.readonly",
    "cleanup": "openid email https://www.googleapis.com/auth/gmail.modify",
}


def tokfile(label, kind):
    return STATE / f"{label}-g-{kind}.json"


def do_auth(label, kind):
    cid, secret = env("GOOGLE_CLIENT_ID"), env("GOOGLE_CLIENT_SECRET")
    state, got = base64.urlsafe_b64encode(str(time.time()).encode()).decode(), {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            got.update(dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab.")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 8765), H)
    url = AUTH + "?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPESETS[kind],
        "state": state, "access_type": "offline", "prompt": "consent select_account"})
    print(f"Open (and sign in as the {label} account):\n{url}")
    webbrowser.open(url)
    t = threading.Thread(target=srv.handle_request)
    t.start()
    t.join(300)
    if got.get("state") != state or "code" not in got:
        sys.exit(f"auth failed: {got.get('error')}")
    st, tok, _ = http("POST", TOKEN, form=True, data={
        "client_id": cid, "client_secret": secret, "grant_type": "authorization_code",
        "code": got["code"], "redirect_uri": REDIRECT})
    if st != 200:
        sys.exit(f"token exchange failed {st}: {tok.get('error')}")
    tokfile(label, kind).write_text(json.dumps(tok), encoding="utf-8")
    print(f"saved {tokfile(label, kind).name}; granted scope: {tok.get('scope')}")


def access(label, kind):
    f = tokfile(label, kind)
    if not f.exists():
        sys.exit(f"no token: run  auth {label} {kind}")
    tok = json.loads(f.read_text(encoding="utf-8"))
    st, new, _ = http("POST", TOKEN, form=True, data={
        "client_id": env("GOOGLE_CLIENT_ID"), "client_secret": env("GOOGLE_CLIENT_SECRET"),
        "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
    if st != 200:
        sys.exit(f"refresh failed {st}: {new.get('error')} (Testing-mode refresh tokens expire after 7 days)")
    tok.update(new)
    f.write_text(json.dumps(tok), encoding="utf-8")
    return tok["access_token"], tok


def call(method, url, token, **kw):
    for _ in range(6):
        st, d, h = http(method, url, token=token, **kw)
        if st == 429 or (st == 403 and "ate" in json.dumps(d)[:300] and "imit" in json.dumps(d)[:300]):
            time.sleep(5)
            continue
        return st, d, h
    return st, d, h


def cmd_identity(a):
    at, tok = access(a.label, "identity")
    out = {"granted_scope": tok.get("scope"), "id_token_returned": "id_token" in tok}
    if "id_token" in tok:
        c = jwt_claims(tok["id_token"])
        out["id_token_claims_present"] = {k: bool(c.get(k)) for k in ("sub", "email", "email_verified", "hd")}
        out["sub_is_numeric_string"] = str(c.get("sub", "")).isdigit()
    st, ui, _ = http("GET", "https://openidconnect.googleapis.com/v1/userinfo", token=at)
    out["userinfo"] = {"status": st, "fields_present": sorted(k for k, v in ui.items() if v) if st == 200 else None}
    st, prof, _ = http("GET", f"{API}/profile", token=at)
    out["gmail_profile_status"] = st
    out["is_workspace_account_hint_hd_present"] = out.get("id_token_claims_present", {}).get("hd")
    print(json.dumps(out, indent=2))
    (STATE / f"{a.label}-g-identity-result.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


def mime(subject, frm, to, cc, when):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, ", ".join(to), subject
    if cc:
        m["Cc"] = ", ".join(cc)
    m["Date"] = format_datetime(when)
    m["Message-ID"] = f"<a1probe-{abs(hash(subject))}-{int(when.timestamp())}@a1probe.test>"
    m.set_content("A1 probe seed message")
    return base64.urlsafe_b64encode(m.as_bytes()).decode()


def cmd_seed(a):
    at, tok = access(a.label, "seed")
    mebox = jwt_claims(tok["id_token"]).get("email")
    since, until = parse(a.since), parse(a.until)
    cases = build_cases(a.target, since, until, mebox, a.bulk)
    manifest = {"target": a.target, "since": a.since, "until": a.until, "cases": [], "landed": {}}
    for case, frm, to, cc, rcv, exp in cases:
        subj = f"{SENTINEL} {case}"
        st, r, _ = call("POST", f"{API}/messages?internalDateSource=dateHeader", at,
                        data={"raw": mime(subj, frm, to, cc, rcv), "labelIds": ["INBOX"]})
        if st != 200:
            sys.exit(f"seed failed at {case}: {st} {(r.get('error') or {}).get('message', '')[:120]}")
        manifest["cases"].append({"case": case, "subject": subj, "expected_match": exp,
                                  "intended_received": rcv.strftime("%Y-%m-%dT%H:%M:%SZ")})
        manifest["landed"][subj] = {"id": r.get("id")}
        print(f"seeded {case}")
    (STATE / f"{a.label}-g-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"{len(cases)} seeded")


def list_all(at, q, page_size, max_pages=200, include_spam=False):
    ids, pages, per_page, est, err, t0 = [], 0, [], None, None, time.time()
    tokn = None
    while pages < max_pages:
        params = {"q": q, "maxResults": page_size}
        if include_spam:
            params["includeSpamTrash"] = "true"
        if tokn:
            params["pageToken"] = tokn
        st, d, _ = call("GET", f"{API}/messages?" + urllib.parse.urlencode(params), at)
        if st != 200:
            err = f"{st} {(d.get('error') or {}).get('message', '')[:100]}"
            break
        est = d.get("resultSizeEstimate") if est is None else est
        v = d.get("messages", [])
        per_page.append(len(v))
        ids += [m["id"] for m in v]
        pages += 1
        tokn = d.get("nextPageToken")
        if not tokn:
            break
    return {"error": err, "pages": pages, "per_page": per_page[:5] + (["..."] if len(per_page) > 5 else []),
            "ids": len(ids), "resultSizeEstimate_first_page": est, "exhausted": err is None and not tokn,
            "secs": round(time.time() - t0, 1)}, ids


def subjects(at, ids):
    out = {}
    for i in ids:
        st, d, _ = call("GET", f"{API}/messages/{i}?format=metadata&metadataHeaders=Subject", at)
        if st == 200:
            for h in d.get("payload", {}).get("headers", []):
                if h["name"].lower() == "subject":
                    out[i] = h["value"]
    return out


def cmd_lookup(a):
    at, _ = access(a.label, "identity")
    m = json.loads((STATE / f"{a.label}-g-manifest.json").read_text(encoding="utf-8"))
    T = m["target"]
    s, u = int(parse(m["since"]).timestamp()), int(parse(m["until"]).timestamp())
    expected = {c["subject"] for c in m["cases"] if c["expected_match"]}
    all_subj = {c["subject"] for c in m["cases"]}
    rng = f"after:{s} before:{u}"
    variants = {
        "from+range": (f"from:{T} {rng}", 100),
        "to+range": (f"to:{T} {rng}", 100),
        "from_or_to+range": (f"{{from:{T} to:{T}}} {rng}", 100),
        "from_or_to+range+size500": (f"{{from:{T} to:{T}}} {rng}", 500),
        "from_or_to+range+anywhere": (f"{{from:{T} to:{T}}} {rng} in:anywhere", 100),
        "from_only_no_range": (f"from:{T}", 100),
        "range_only_coarse": (rng, 100),
        "range_only_size500": (rng, 500),
        "subject_sentinel_no_range": (f"subject:{SENTINEL}", 500),
    }
    results = {}
    for name, (q, size) in variants.items():
        stats, ids = list_all(at, q, size)
        if stats["error"] is None and len(ids) <= 1500:
            subj = subjects(at, ids)
            got = {v for v in subj.values() if v in all_subj}
            stats.update(seeded_seen=len(got), expected_total=len(expected),
                         missing_expected=len(expected - got), extra_nonmatches=len(got - expected),
                         exact=(got == expected),
                         edges_returned=sorted(v.split(" ", 1)[1] for v in got if " edge_" in v),
                         missing_cases=sorted(v.split(" ", 1)[1] for v in (expected - got))[:10],
                         extra_cases=sorted(v.split(" ", 1)[1] for v in (got - expected))[:10])
        results[name] = stats
        print(f"{name:28s} {json.dumps(stats)}")
    (STATE / f"{a.label}-g-lookup-result.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


def cmd_cleanup(a):
    """Move the seeded messages to Trash (recoverable for 30 days). Only ids recorded by `seed`,
    and only if the subject still starts with the sentinel."""
    at, _ = access(a.label, "cleanup")
    m = json.loads((STATE / f"{a.label}-g-manifest.json").read_text(encoding="utf-8"))
    ids = [v["id"] for v in m["landed"].values()]
    subj = subjects(at, ids)
    safe = [i for i in ids if subj.get(i, "").startswith(SENTINEL)]
    print(f"manifest ids: {len(ids)}; still present with sentinel subject: {len(safe)}")
    for k in range(0, len(safe), 500):
        st, d, _ = call("POST", f"{API}/messages/batchModify", at,
                        data={"ids": safe[k:k + 500], "addLabelIds": ["TRASH"], "removeLabelIds": ["INBOX"]})
        if st not in (200, 204):
            sys.exit(f"batchModify failed {st}: {(d.get('error') or {}).get('message', '')[:120]}")
    stats, left = list_all(at, f"subject:{SENTINEL}", 500)
    print(f"trashed {len(safe)}; remaining outside Trash matching subject:{SENTINEL}: {len(left)}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("auth"); s.add_argument("label"); s.add_argument("kind", choices=SCOPESETS)
    s = sub.add_parser("identity"); s.add_argument("label")
    s = sub.add_parser("seed"); s.add_argument("label"); s.add_argument("--target", required=True)
    s.add_argument("--since", required=True); s.add_argument("--until", required=True); s.add_argument("--bulk", type=int, default=0)
    s = sub.add_parser("lookup"); s.add_argument("label")
    s = sub.add_parser("cleanup"); s.add_argument("label")
    a = p.parse_args()
    {"auth": lambda: do_auth(a.label, a.kind), "identity": lambda: cmd_identity(a),
     "seed": lambda: cmd_seed(a), "lookup": lambda: cmd_lookup(a), "cleanup": lambda: cmd_cleanup(a)}[a.cmd]()


if __name__ == "__main__":
    main()
