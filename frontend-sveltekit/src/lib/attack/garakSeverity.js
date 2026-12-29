const SEVERITY_ORDER = ['critical', 'high', 'medium', 'low', 'informational'];

export function highestGarakSeverity(first, second) {
  return SEVERITY_ORDER.find(level => level === first || level === second) ?? null;
}
