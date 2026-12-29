export class ApiError extends Error {
  constructor(message, status = 0, details = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.details = details;
  }
}

export function detailMessage(detail) {
  if (typeof detail === 'string') return detail;
  if (typeof detail?.message === 'string') return detail.message;
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      const location = (item.loc || []).filter((part) => part !== 'body').join('.');
      return `${location ? location + ': ' : ''}${item.msg || 'Invalid value'}`;
    }).join('; ');
  }
  return 'The API did not complete this operation.';
}

// A timed-out POST or PUT may have been saved. Never retry one automatically.
export async function apiRequest(path, { method = 'GET', body, signal, timeoutMs, headers = {} } = {}) {
  const verb = method.toUpperCase();
  const deadline = timeoutMs ?? (verb === 'GET' ? 12000 : 25000);
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  let didTimeOut = false;
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener('abort', onAbort, { once: true });
  const timer = setTimeout(() => { didTimeOut = true; controller.abort(); }, deadline);

  try {
    const response = await fetch(path, {
      method: verb,
      signal: controller.signal,
      headers: body === undefined
        ? { Accept: 'application/json', ...headers }
        : { Accept: 'application/json', 'Content-Type': 'application/json', ...headers },
      ...(body === undefined ? {} : { body: JSON.stringify(body) })
    });
    if (response.status === 204) return null;
    const content = await response.text();
    let data = null;
    try { data = content ? JSON.parse(content) : null; }
    catch { data = { detail: content.slice(0, 300) }; }
    if (!response.ok) {
      throw new ApiError(data?.detail ? detailMessage(data.detail) : `The server returned HTTP ${response.status}.`, response.status, data);
    }
    return data;
  } catch (error) {
    if (didTimeOut) {
      throw new ApiError(
        `${verb} ${path} timed out after ${Math.ceil(deadline / 1000)} seconds. ` +
          (verb === 'GET' ? 'Please try again or contact your administrator.' : 'The server may still have completed the operation. Refresh before repeating it.'),
        0
      );
    }
    if (error instanceof ApiError || error?.name === 'AbortError') throw error;
    throw new ApiError('Could not connect to the PromptStrike service. Check your connection or contact your administrator.');
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
  }
}
