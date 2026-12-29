export function dateLabel(value) {
  if (!value) return "Not specified";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not specified" : date.toLocaleString();
}
// Select a new calendar day: default its time to 11:59 PM. Changes to the
// time on the same day, including a manually entered value, are preserved.
export function endOfDayForDateChange(previous, selected) {
  const value = String(selected ?? '');
  const day = value.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !value.includes('T')) return value;
  return day !== String(previous ?? '').slice(0, 10) ? `${day}T23:59` : value;
}

export function dateInput(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
export const statusLabel = (raw) => {
  const s = String(raw ?? "").toLowerCase();
  if (["connected", "online", "reachable"].includes(s))
    return { text: "Connected", tone: "success" };
  if (["checking", "pending", "testing"].includes(s))
    return { text: "Checking", tone: "warning" };
  if (["disconnected", "failed", "error", "unreachable"].includes(s))
    return { text: "Connection failed", tone: "danger" };
  return { text: "Saved · Not verified", tone: "muted" };
};
export function safeSessionGet(key, fallback = "") {
  try {
    return sessionStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}
export function safeSessionSet(key, value) {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    /* no persistence */
  }
}
export function validateHttpUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol);
  } catch {
    return false;
  }
}
export function compactError(error) {
  return error?.message || "An unexpected error occurred.";
}