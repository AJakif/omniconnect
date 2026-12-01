/*!
 * <omniconnect-connect>: embeddable, white-label "connect your account" button.
 *
 *   <script type="module" src="https://YOUR-OMNICONNECT/widget/omniconnect-connect.js"></script>
 *   <omniconnect-connect connect-url="..."></omniconnect-connect>
 *
 * `connect-url` is created by YOUR backend (SDK: oc.connect_url("google", "alice")). It is
 * single-use and expires after 10 minutes, so the browser never holds your API key.
 *
 * Attributes: connect-url (required), label (default "Connect"), disabled.
 * Slot:       custom button content (overrides label).
 * Events:     omniconnect:click (cancelable; preventDefault to handle navigation yourself),
 *             omniconnect:error.
 * Styling:    CSS custom properties --oc-bg, --oc-color, --oc-radius, --oc-padding, --oc-font,
 *             --oc-border, --oc-focus; or ::part(button). No logo or vendor name is rendered.
 */
class OmniConnectConnect extends HTMLElement {
  static get observedAttributes() {
    return ["connect-url", "label", "disabled"];
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: inline-block; }
        button {
          font: var(--oc-font, inherit);
          background: var(--oc-bg, #111827);
          color: var(--oc-color, #ffffff);
          border: var(--oc-border, 1px solid transparent);
          border-radius: var(--oc-radius, 8px);
          padding: var(--oc-padding, 0.6em 1.2em);
          cursor: pointer;
        }
        button:hover:not(:disabled) { filter: brightness(1.1); }
        button:focus-visible { outline: 2px solid var(--oc-focus, #2563eb); outline-offset: 2px; }
        button:disabled { opacity: 0.5; cursor: not-allowed; }
      </style>
      <button part="button" type="button"><slot></slot></button>`;
    this._button = this.shadowRoot.querySelector("button");
    this._slot = this.shadowRoot.querySelector("slot");
    this._button.addEventListener("click", () => this._onClick());
  }

  connectedCallback() {
    this._render();
  }

  attributeChangedCallback() {
    this._render();
  }

  /** Returns the validated URL, or null. Only http(s) is accepted (never javascript:, data:). */
  get _url() {
    const raw = this.getAttribute("connect-url");
    if (!raw) return null;
    try {
      const u = new URL(raw, document.baseURI);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
    } catch (_) {
      return null;
    }
  }

  _render() {
    if (!this.hasChildNodes()) this._slot.textContent = this.getAttribute("label") || "Connect";
    this._button.disabled = this.hasAttribute("disabled") || !this._url;
  }

  _onClick() {
    const url = this._url;
    if (!url) {
      this.dispatchEvent(new CustomEvent("omniconnect:error", { bubbles: true, composed: true,
        detail: { code: "invalid_connect_url", message: "connect-url is missing or not an http(s) URL." } }));
      return;
    }
    const ev = new CustomEvent("omniconnect:click", { bubbles: true, composed: true, cancelable: true, detail: { url } });
    if (this.dispatchEvent(ev)) window.location.assign(url);
  }
}

if (!customElements.get("omniconnect-connect")) {
  customElements.define("omniconnect-connect", OmniConnectConnect);
}
