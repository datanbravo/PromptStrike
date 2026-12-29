// Supported targets are limited to approved provider configurations.
// A saved legacy connection is never treated as permission to use it.
const blocked = /anthropic|claude|api\.anthropic\.com/i;

export const PROVIDERS = [
  "Local / Ollama",
  "OpenAI",
  "Groq",
  "Google",
  "Microsoft / Azure",
  "xAI",
  "Other approved provider",
];

export function restrictedTarget(llm) {
  const values = [llm?.provider, llm?.name, llm?.model, llm?.connection_url];
  return values.some((value) => blocked.test(String(value ?? "")));
}

export function safeTarget(llm) {
  return Boolean(llm && !restrictedTarget(llm));
}

export function connectionLabel(value) {
  const status = String(value ?? "").toLowerCase();
  if (["connected", "online", "reachable", "healthy"].includes(status))
    return { text: "Connected", tone: "success" };
  if (["checking", "pending", "testing"].includes(status))
    return { text: "Checking", tone: "warning" };
  if (["disconnected", "failed", "error", "unreachable"].includes(status))
    return { text: "Connection failed", tone: "danger" };
  return { text: "Saved, not checked", tone: "muted" };
}

export function diagnoseConnection(input, httpStatus = 0) {
  const code = String(input?.code || input?.reason || "").toLowerCase();
  const reason = String(input?.message || input?.detail || input?.error || "");
  if (input?.connected === true || ["connected", "ok"].includes(input?.status))
    return "Connection established and verified by the server.";
  if (httpStatus === 403 || /HTTP 403|access denied/i.test(reason))
    return "Access denied (HTTP 403). Check provider permissions or network restrictions.";
  if (
    httpStatus === 401 ||
    /auth|credential|api.?key|unauthori/.test(code + " " + reason)
  )
    return "Authentication failed. Check the credentials for this connection.";
  if (
    httpStatus === 404 ||
    /model.*not found|unknown model|not.*installed/.test(code + " " + reason)
  )
    return "Requested model unavailable. Refresh the provider model list and select an installed model.";
  if (
    httpStatus === 408 ||
    httpStatus === 504 ||
    /timeout|timed out/.test(code + " " + reason)
  )
    return "The endpoint timed out. Check service availability, model load time and network routing.";
  if (
    /dns|refused|unreachable|no route|connect/.test(code + " " + reason) ||
    httpStatus === 502 ||
    httpStatus === 503
  )
    return "Endpoint unreachable. Check the URL, Docker networking and whether the model server is running.";
  if (
    input?.connected === true ||
    input?.status === "connected" ||
    input?.status === "ok"
  )
    return "Connection established and verified by the server.";
  return (
    reason ||
    "The connection test finished without a clear diagnosis. Contact your administrator for details."
  );
}

export function modelIdentityKey(llm) {
  return [llm?.provider, llm?.model, llm?.connection_url]
    .map((x) =>
      String(x ?? "")
        .trim()
        .toLowerCase(),
    )
    .join("|");
}
