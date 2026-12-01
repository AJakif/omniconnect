// Behavioural test of <omniconnect-connect> against a minimal DOM stub (no browser needed).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../../core/api/static/omniconnect-connect.js"), "utf8");

// ---- stub ---------------------------------------------------------------
class Ev { constructor(type, init = {}) { this.type = type; this.detail = init.detail; this.cancelable = !!init.cancelable; this.defaultPrevented = false; }
  preventDefault() { if (this.cancelable) this.defaultPrevented = true; } }
globalThis.CustomEvent = Ev;
const navigations = [];
globalThis.window = { location: { assign: (u) => navigations.push(u) } };
globalThis.document = { baseURI: "https://app.example/page" };
const registry = new Map();
globalThis.customElements = { get: (n) => registry.get(n), define: (n, c) => registry.set(n, c) };
globalThis.HTMLElement = class {
  constructor() { this._attrs = {}; this._listeners = {}; this._children = 0; }
  attachShadow() {
    const button = { disabled: false, handlers: {}, addEventListener(t, f) { this.handlers[t] = f; } };
    const slot = { textContent: "" };
    this.shadowRoot = { set innerHTML(_) {}, querySelector: (s) => (s === "button" ? button : slot) };
    return this.shadowRoot;
  }
  getAttribute(n) { return n in this._attrs ? this._attrs[n] : null; }
  hasAttribute(n) { return n in this._attrs; }
  hasChildNodes() { return this._children > 0; }
  addEventListener(t, f) { (this._listeners[t] ||= []).push(f); }
  dispatchEvent(e) { (this._listeners[e.type] || []).forEach((f) => f(e)); return !e.defaultPrevented; }
};

(0, eval)(src);
const Widget = registry.get("omniconnect-connect");
assert.ok(Widget, "custom element registered");

function make(attrs) {
  const el = new Widget();
  el._attrs = { ...attrs };
  el.connectedCallback();
  return el;
}
const click = (el) => el._button.handlers.click();

// 1. valid https URL: button enabled, default label, click navigates
{
  const el = make({ "connect-url": "https://oc.example/v1/connect/start?session=ocs_abc" });
  assert.equal(el._button.disabled, false);
  assert.equal(el._slot.textContent, "Connect");
  click(el);
  assert.deepEqual(navigations.splice(0), ["https://oc.example/v1/connect/start?session=ocs_abc"]);
}
// 2. custom label
assert.equal(make({ "connect-url": "https://x.example/a", label: "Link my Google" })._slot.textContent, "Link my Google");
// 3. dangerous / invalid URLs: disabled, no navigation, error event
for (const bad of ["javascript:alert(1)", "data:text/html,hi", "vbscript:x", "file:///etc/passwd", "http://[bad"]) {
  const el = make({ "connect-url": bad });
  assert.equal(el._button.disabled, true, bad);
  const errors = [];
  el.addEventListener("omniconnect:error", (e) => errors.push(e.detail.code));
  click(el);
  assert.deepEqual(errors, ["invalid_connect_url"], bad);
  assert.equal(navigations.length, 0, bad);
}
// 4. missing URL: disabled
assert.equal(make({})._button.disabled, true);
// 5. disabled attribute
assert.equal(make({ "connect-url": "https://x.example/a", disabled: "" })._button.disabled, true);
// 6. cancelable click event lets the host app take over navigation
{
  const el = make({ "connect-url": "https://x.example/a" });
  let seen;
  el.addEventListener("omniconnect:click", (e) => { seen = e.detail.url; e.preventDefault(); });
  click(el);
  assert.equal(seen, "https://x.example/a");
  assert.equal(navigations.length, 0);
}
// 7. relative URL resolves against the page
{
  const el = make({ "connect-url": "/v1/connect/start?session=ocs_q" });
  click(el);
  assert.deepEqual(navigations.splice(0), ["https://app.example/v1/connect/start?session=ocs_q"]);
}
// 8. re-defining is a no-op (script included twice)
(0, eval)(src);
console.log("widget ok");
