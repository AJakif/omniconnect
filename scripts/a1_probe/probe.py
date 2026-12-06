"""A1 throwaway probe: verify Microsoft Graph mail behaviour on real test mailboxes.

NOT product code. Stdlib only. Tokens and raw output go to scripts/a1_probe/.state/ (git-ignored).
Use throwaway test mailboxes only: `seed` writes messages into the mailbox.

One-time: add this redirect URI (platform Web) to the Microsoft app registration:
    http://localhost:8765/callback
Client id/secret are read from the repo's .env (OMNICONNECT_MICROSOFT_CLIENT_ID / _SECRET).

Usage (LABEL names the account type, e.g. outlookcom or m365):
    python scripts/a1_probe/probe.py auth   LABEL seed|legacy|identity
    python scripts/a1_probe/probe.py identity LABEL
    python scripts/a1_probe/probe.py seed   LABEL --target customer@example.test \
        --since 2026-11-01T00:00:00Z --until 2026-11-15T00:00:00Z [--bulk 600]
    python scripts/a1_probe/probe.py lookup LABEL        # filter variants + paging + caps
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(__file__).resolve().parent / ".state"
STATE.mkdir(exist_ok=True)
GRAPH = "https://graph.microsoft.com/v1.0"
AUTH = "https://login.microsoftonline.com/common/oauth2/v2.0"
REDIRECT = "http://localhost:8765/callback"
SENTINEL = "A1PROBE"
SCOPESETS = {
    "legacy": "offline_access Files.Read Mail.Read",  # what 0.1.0 stored
    "identity": "offline_access Mail.Read openid profile email User.Read",
    "seed": "offline_access Mail.ReadWrite openid profile email User.Read",
}


def env(key: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"OMNICONNECT_{key}="):
            return line.split("=", 1)[1].strip()
    sys.exit(f"OMNICONNECT_{key} missing in .env (see docs/oauth-setup.md, Microsoft section)")


# ---- http ---------------------------------------------------------------------------------
def http(method, url, *, data=None, headers=None, token=None, form=False):
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded" if form else "application/json")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw[:300].decode("utf-8", "replace")}
        return e.code, payload, dict(e.headers)


def jwt_claims(tok: str) -> dict:
    p = tok.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


# ---- auth ---------------------------------------------------------------------------------
def tokfile(label, kind):
    return STATE / f"{label}-{kind}.json"


def do_auth(label, kind):
    cid, secret = env("MICROSOFT_CLIENT_ID"), env("MICROSOFT_CLIENT_SECRET")
    state, got = base64.urlsafe_b64encode(str(time.time()).encode()).decode(), {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            got.update(q)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab.")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 8765), H)
    url = f"{AUTH}/authorize?" + urllib.parse.urlencode(
        {"client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPESETS[kind],
         "state": state, "prompt": "select_account"})
    print(f"Open (and sign in as the {label} account):\n{url}")
    webbrowser.open(url)
    t = threading.Thread(target=srv.handle_request)
    t.start()
    t.join(300)
    if got.get("state") != state or "code" not in got:
        sys.exit(f"auth failed: {got.get('error')} {got.get('error_description', '')[:200]}")
    st, tok, _ = http("POST", f"{AUTH}/token", form=True, data={
        "client_id": cid, "client_secret": secret, "grant_type": "authorization_code",
        "code": got["code"], "redirect_uri": REDIRECT, "scope": SCOPESETS[kind]})
    if st != 200:
        sys.exit(f"token exchange failed {st}: {tok.get('error')} {tok.get('error_description', '')[:200]}")
    tok["scope_requested"] = SCOPESETS[kind]
    tokfile(label, kind).write_text(json.dumps(tok), encoding="utf-8")
    print(f"saved {tokfile(label, kind).name}; granted scope: {tok.get('scope')}")


def access(label, kind):
    f = tokfile(label, kind)
    if not f.exists():
        sys.exit(f"no token: run  auth {label} {kind}")
    tok = json.loads(f.read_text(encoding="utf-8"))
    st, new, _ = http("POST", f"{AUTH}/token", form=True, data={
        "client_id": env("MICROSOFT_CLIENT_ID"), "client_secret": env("MICROSOFT_CLIENT_SECRET"),
        "grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "scope": SCOPESETS[kind]})
    if st != 200:
        sys.exit(f"refresh failed {st}: {new.get('error')}")
    tok.update(new)
    f.write_text(json.dumps(tok), encoding="utf-8")
    return tok["access_token"], tok


# ---- identity -----------------------------------------------------------------------------
def cmd_identity(a):
    out = {}
    for kind in ("legacy", "identity"):
        if not tokfile(a.label, kind).exists():
            out[kind] = "no token (run auth)"
            continue
        at, tok = access(a.label, kind)
        st, me, _ = http("GET", f"{GRAPH}/me", token=at)
        r = {"granted_scope": tok.get("scope"), "me_status": st,
             "me_error": (me.get("error") or {}).get("code") if st != 200 else None,
             "me_fields_present": sorted(k for k, v in me.items() if v and not k.startswith("@")) if st == 200 else None,
             "id_token_returned": "id_token" in tok}
        if "id_token" in tok:
            c = jwt_claims(tok["id_token"])
            r["id_token_claims_present"] = {k: bool(c.get(k)) for k in ("sub", "oid", "tid", "email", "preferred_username")}
            r["tid_is_consumer_tenant"] = c.get("tid") == "9188040d-6c67-4c5b-b112-36a304b66dad"
        access_claims = {}
        try:
            access_claims = jwt_claims(at)  # personal-account tokens may be opaque
        except Exception:
            r["access_token_is_jwt"] = False
        r["access_token_claims_present"] = {k: bool(access_claims.get(k)) for k in ("oid", "tid", "sub")} if access_claims else None
        out[kind] = r
    print(json.dumps(out, indent=2))
    (STATE / f"{a.label}-identity-result.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


# ---- seeding ------------------------------------------------------------------------------
def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def build_cases(target, since, until, me, bulk):
    """(case, from, to[], cc[], received, expected_match)"""
    user, dom = target.split("@")
    other = "other.sender@example.test"
    mid = since + (until - since) / 2
    s = timedelta(seconds=1)
    c = [
        ("sender_exact", target, [me], [], mid, True),
        ("sender_upper", target.upper(), [me], [], mid + s, True),
        ("to_exact", other, [target], [], mid + 2 * s, True),
        ("to_upper", other, [target.upper()], [], mid + 3 * s, True),
        ("to_multi", other, [other, target], [], mid + 4 * s, True),
        ("cc_only", other, [me], [target], mid + 5 * s, False),
        ("alias_plus", f"{user}+tag@{dom}", [me], [], mid + 6 * s, False),
        ("alias_to_plus", other, [f"{user}+tag@{dom}"], [], mid + 7 * s, False),
        ("similar_domain", f"{user}@{dom.replace('.test', '.co')}", [me], [], mid + 8 * s, False),
        ("similar_user", f"x{user}@{dom}", [me], [], mid + 9 * s, False),
        ("subdomain", f"{user}@mail.{dom}", [me], [], mid + 10 * s, False),
        ("edge_at_since", target, [me], [], since, True),
        ("edge_before_since", target, [me], [], since - s, False),
        ("edge_last_second", target, [me], [], until - s, True),
        ("edge_at_until", target, [me], [], until, False),
    ]
    for i in range(bulk):  # spread across window, alternating sender/recipient matches + noise
        t = since + (until - since) * (i + 1) / (bulk + 2)
        kind = i % 3
        if kind == 0:
            c.append((f"bulk_sender_{i}", target, [me], [], t, True))
        elif kind == 1:
            c.append((f"bulk_to_{i}", other, [target], [], t, True))
        else:
            c.append((f"bulk_noise_{i}", other, [me], [], t, False))
    return c


def cmd_seed(a):
    at, _ = access(a.label, "seed")
    st, me, _ = http("GET", f"{GRAPH}/me", token=at)
    if st != 200:
        sys.exit(f"/me failed {st}")
    mebox = me.get("mail") or me.get("userPrincipalName")
    since, until = parse(a.since), parse(a.until)
    cases = build_cases(a.target, since, until, mebox, a.bulk)
    manifest = {"target": a.target, "since": a.since, "until": a.until, "cases": [], "landed": {}}
    for case, frm, to, cc, rcv, exp in cases:
        subj = f"{SENTINEL} {case}"
        body = {
            "subject": subj,
            "body": {"contentType": "text", "content": "A1 probe seed message"},
            "from": {"emailAddress": {"address": frm}},
            "toRecipients": [{"emailAddress": {"address": x}} for x in to],
            "ccRecipients": [{"emailAddress": {"address": x}} for x in cc],
            "singleValueExtendedProperties": [
                {"id": "Integer 0x0E07", "value": "1"},  # PR_MESSAGE_FLAGS = read, not draft
                {"id": "SystemTime 0x0E06", "value": iso(rcv)},  # PR_MESSAGE_DELIVERY_TIME
                {"id": "SystemTime 0x0039", "value": iso(rcv)},  # PR_CLIENT_SUBMIT_TIME
            ],
        }
        st, r, h = http("POST", f"{GRAPH}/me/mailFolders/inbox/messages", data=body, token=at)
        if st == 429:
            time.sleep(int(h.get("Retry-After", "10")))
            st, r, h = http("POST", f"{GRAPH}/me/mailFolders/inbox/messages", data=body, token=at)
        if st not in (200, 201):
            sys.exit(f"seed failed at {case}: {st} {(r.get('error') or {}).get('code')}")
        manifest["cases"].append({"case": case, "subject": subj, "expected_match": exp, "intended_received": iso(rcv)})
        manifest["landed"][subj] = {"receivedDateTime": r.get("receivedDateTime"), "isDraft": r.get("isDraft"),
                                    "from": ((r.get("from") or {}).get("emailAddress") or {}).get("address")}
        print(f"seeded {case:24s} landed receivedDateTime={r.get('receivedDateTime')} isDraft={r.get('isDraft')}")
    (STATE / f"{a.label}-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    bad = [k for k, v in manifest["landed"].items()
           if v["receivedDateTime"] is None or v["isDraft"]]
    print(f"\n{len(cases)} seeded; {len(bad)} did NOT land as received (draft/no date)."
          " If any, extended-property seeding does not work on this account type: report before continuing.")


# ---- lookup probe -------------------------------------------------------------------------
def pager(url, token, headers=None, max_pages=400):
    pages, items, first_status, err, per_page, t0 = 0, [], None, None, [], time.time()
    hdrs = dict(headers or {})
    while url and pages < max_pages:
        st, d, h = http("GET", url, token=token, headers=hdrs)
        if first_status is None:
            first_status = st
        if st == 429:
            time.sleep(int(h.get("Retry-After", "5")))
            continue
        if st != 200:
            err = f"{st} {(d.get('error') or {}).get('code')}: {(d.get('error') or {}).get('message', '')[:120]}"
            break
        v = d.get("value", [])
        per_page.append(len(v))
        items += v
        pages += 1
        url = d.get("@odata.nextLink")
    return {"status": first_status, "error": err, "pages": pages, "per_page": per_page[:5] + (["..."] if len(per_page) > 5 else []),
            "items": len(items), "exhausted": url is None and err is None, "secs": round(time.time() - t0, 1)}, items


def cmd_lookup(a):
    at, _ = access(a.label, "identity")
    m = json.loads((STATE / f"{a.label}-manifest.json").read_text(encoding="utf-8"))
    T, since, until = m["target"], m["since"], m["until"]
    expected = {c["subject"] for c in m["cases"] if c["expected_match"]}
    all_subj = {c["subject"] for c in m["cases"]}
    sel = "id,subject,from,toRecipients,receivedDateTime"
    rng = f"receivedDateTime ge {since} and receivedDateTime lt {until}"
    frm = f"from/emailAddress/address eq '{T}'"
    to = f"toRecipients/any(r:r/emailAddress/address eq '{T}')"
    q = urllib.parse.quote
    base = f"{GRAPH}/me/messages?$select={sel}&$top="
    variants = {
        "filter_from+range": f"{base}100&$filter={q(frm + ' and ' + rng)}",
        "filter_from+range+orderby": f"{base}100&$filter={q(frm + ' and ' + rng)}&$orderby=receivedDateTime desc",
        "filter_to_any+range": f"{base}100&$filter={q(to + ' and ' + rng)}",
        "filter_to_any+range+orderby": f"{base}100&$filter={q(to + ' and ' + rng)}&$orderby=receivedDateTime desc",
        "filter_from_or_to+range": f"{base}100&$filter={q('(' + frm + ' or ' + to + ') and ' + rng)}",
        "search_from": f'{base}100&$search="from:{T}"',
        "search_to": f'{base}100&$search="to:{T}"',
        "range_only_coarse": f"{base}100&$filter={q(rng)}&$orderby=receivedDateTime desc",
        "range_only_top1000": f"{base}1000&$filter={q(rng)}&$orderby=receivedDateTime desc",
        "all_no_filter_paging": f"{base}100&$orderby=receivedDateTime desc",
    }
    results = {}
    for name, url in variants.items():
        stats, items = pager(url, at, {"Prefer": 'IdType="ImmutableId"'})
        got = {i["subject"] for i in items if i.get("subject", "").startswith(SENTINEL)}
        got_in_scope = {s for s in got if s in all_subj}
        stats.update(
            seeded_seen=len(got_in_scope), expected_total=len(expected),
            missing_expected=len(expected - got_in_scope), extra_nonmatches=len(got_in_scope - expected),
            exact=(got_in_scope == expected) if stats["error"] is None else None,
        )
        # window edges: which edge cases were returned
        stats["edges_returned"] = sorted(s.split(" ", 1)[1] for s in got_in_scope if " edge_" in s)
        results[name] = stats
        print(f"{name:32s} {json.dumps(stats)}")
    (STATE / f"{a.label}-lookup-result.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("auth"); s.add_argument("label"); s.add_argument("kind", choices=SCOPESETS)
    s = sub.add_parser("identity"); s.add_argument("label")
    s = sub.add_parser("seed"); s.add_argument("label"); s.add_argument("--target", required=True)
    s.add_argument("--since", required=True); s.add_argument("--until", required=True); s.add_argument("--bulk", type=int, default=0)
    s = sub.add_parser("lookup"); s.add_argument("label")
    a = p.parse_args()
    {"auth": lambda: do_auth(a.label, a.kind), "identity": lambda: cmd_identity(a),
     "seed": lambda: cmd_seed(a), "lookup": lambda: cmd_lookup(a)}[a.cmd]()


if __name__ == "__main__":
    main()
