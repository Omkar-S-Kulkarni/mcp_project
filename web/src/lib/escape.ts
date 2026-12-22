/**
 * Helpers for safely displaying untrusted dataset text (restaurant names,
 * dish names, descriptions, and reviews) in the UI.
 *
 * Note: React JSX automatically escapes HTML entities in text nodes.
 * Use `safeDisplayText` inside JSX to strip control characters without
 * double-escaping `&`/`<`/`>`, and `escapeHtml` for raw HTML strings.
 */

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/g;

export function safeDisplayText(value: string | null | undefined, maxLength = 300): string {
  if (!value) return "";
  const cleaned = value.replace(CONTROL_CHARS_RE, " ").replace(/\s+/g, " ").trim();
  if (cleaned.length > maxLength) {
    return `${cleaned.slice(0, maxLength).trimEnd()}...`;
  }
  return cleaned;
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}
