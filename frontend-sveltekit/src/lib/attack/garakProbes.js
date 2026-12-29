const validId = (id) => typeof id === 'string' && /^[A-Za-z][A-Za-z0-9_]*\.[A-Za-z][A-Za-z0-9_]*$/.test(id);
export const selectedProbeIds = (selected) => [...new Set(Array.isArray(selected) ? selected : [])];

export function catalogProbeRows(probes, selected = []) {
  const rows = new Map();
  for (const value of Array.isArray(probes) ? probes : []) {
    const row = typeof value === 'string' ? { id: value } : value;
    if (!row || typeof row.id !== 'string' || !row.id || rows.has(row.id)) continue;
    rows.set(row.id, { ...row, description: typeof row.description === 'string' ? row.description : '' });
  }
  for (const id of selectedProbeIds(selected)) {
    if (typeof id === 'string' && !rows.has(id)) rows.set(id, { id, description: '', missing: true });
  }
  return [...rows.values()];
}

export function probeReadiness(probe, extendedDetectors = true) {
  const requirements = (Array.isArray(probe?.prerequisites) ? probe.prerequisites : [])
    .filter(row => row && typeof row === 'object').map(row => ({ ...row,
      applies: extendedDetectors || row.scope !== 'extended',
      label: row.available === true ? 'Present in metadata' : row.available === false ? 'Missing' : 'Not verified' }));
  const missing = requirements.filter(row => row.applies && row.available === false);
  let reason = null;
  if (probe?.missing) reason = 'No longer in the server catalog.';
  else if (!validId(probe?.id)) reason = 'Invalid catalog probe ID.';
  else if (probe.compatible === false) reason = probe.compatibility_reason || 'Not compatible with this target integration.';
  else if (missing.length) reason = `Missing prerequisites: ${missing.map(row => row.name ?? 'name not reported').join(', ')}.`;
  const compatibility = probe?.compatible === true ? 'Text compatible' : probe?.compatible === false ? 'Incompatible' : 'Compatibility not reported';
  return { blocked: reason !== null, reason, compatibility, requirements,
    unverified: requirements.some(row => row.applies && row.available !== true) };
}

export function probeSelectionIssues(selected, probes, extendedDetectors = true) {
  const ids = selectedProbeIds(selected);
  if (!ids.length) return ['Select at least one probe.'];
  const rows = new Map(catalogProbeRows(probes, ids).map(row => [row.id, row]));
  return ids.flatMap(id => {
    const status = probeReadiness(rows.get(id), extendedDetectors);
    return status.blocked ? [`${id}: ${status.reason}`] : [];
  });
}

export function filterProbeRows(rows, query, showSelected, selected) {
  const search = String(query ?? '').trim().toLowerCase();
  const ids = new Set(selectedProbeIds(selected));
  return rows.filter(row => (!showSelected || ids.has(row.id)) &&
    `${row.id} ${row.description}`.toLowerCase().includes(search));
}

export function toggleProbeSelection(selected, id, checked) {
  const ids = selectedProbeIds(selected);
  return checked ? [...new Set([...ids, id])] : ids.filter(value => value !== id);
}
