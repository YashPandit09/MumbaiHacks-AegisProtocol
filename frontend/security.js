/**
 * Shared DOM-security helpers for AegisProtocol frontend.
 *
 * Provides a single escapeHtml() function used everywhere untrusted data
 * (API responses, search results, model output, user input) is rendered into
 * the page, plus safeHref() for validating URLs before placing them in
 * href/src attributes.
 */

// Escape HTML special characters so untrusted text is rendered as inert text.
function escapeHtml(text) {
  if (text == null) return "";
  const div = document.createElement("div");
  div.textContent = String(text);
  return div.innerHTML;
}

// Validate that a URL is http or https before using it in href/src.
function safeHref(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""), window.location.origin);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch (_) {}
  return "";
}

// Build an anchor element with target="_blank" and rel="noopener noreferrer".
function makeSafeLink(url, text) {
  const a = document.createElement("a");
  const href = safeHref(url);
  if (!href) {
    a.textContent = text || url;
    return a;
  }
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  a.textContent = text || href;
  return a;
}

// Build a DOM card from untrusted fields, escaping everything.
function makeClaimCard(fields) {
  const card = document.createElement("div");
  card.className = fields.className || "claim-card";

  if (fields.title) {
    const h = document.createElement("h3");
    h.textContent = fields.title;
    card.appendChild(h);
  }

  if (fields.summary) {
    const p = document.createElement("p");
    p.textContent = fields.summary;
    card.appendChild(p);
  }

  if (fields.url) {
    const a = makeSafeLink(fields.url, fields.linkText || fields.title || "");
    if (a.href) {
      card.appendChild(a);
    }
  }

  return card;
}
