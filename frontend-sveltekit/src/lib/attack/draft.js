// Session storage keeps unsent input across tab switches, reloads and failed requests.
// Storage can be unavailable (private windows, blocked site data), so every access is guarded.

export function loadDraft(key, defaults) {
	try {
		const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null');
		return saved && typeof saved === 'object' ? { ...defaults, ...saved } : { ...defaults };
	} catch {
		return { ...defaults };
	}
}

export function saveDraft(key, value) {
	try {
		sessionStorage.setItem(key, JSON.stringify(value));
	} catch {
		// Keeping the draft in memory is enough when storage is unavailable.
	}
}
