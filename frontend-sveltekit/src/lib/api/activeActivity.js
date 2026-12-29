import { apiRequest, ApiError } from './client.js';
import { listAttacks } from './attacks.js';
import { activeGarakStatus, cancelGarakScan } from './garak.js';

const scansPath = '/api/projects/{project_id}/garak/scans';
export const canReadGarakActivity = caps => Boolean(caps?.paths?.[scansPath]?.get);
export const canCancelGarakActivity = caps => Boolean(caps?.paths?.[`${scansPath}/{scan_id}/cancel`]?.post);

// Saved attacks are definitions; Garak scan snapshots are execution records.
export async function readProjectActivity(projectId, caps) {
  const id = String(projectId);
  const definitions = caps?.attackRead ? await listAttacks(id) : [];
  if (!Array.isArray(definitions)) throw new ApiError('Invalid attack definitions response.', 502);
  if (!canReadGarakActivity(caps)) return { definitions, runs: [], limited: false };

  const data = await apiRequest(`/api/projects/${encodeURIComponent(id)}/garak/scans?limit=100`);
  if (!Array.isArray(data?.items)) throw new ApiError('Invalid Garak activity response.', 502);
  const names = new Map(definitions.map(a => [String(a.attack_id), a.attack_name]));
  const seen = new Set();
  const runs = [];
  for (const scan of data.items) {
    if (String(scan?.project_id) !== id || !scan.scan_id || !scan.attack_id || typeof scan.status !== 'string') {
      throw new ApiError('Garak activity did not match the selected project.', 502);
    }
    if (!activeGarakStatus(scan.status) || seen.has(scan.scan_id)) continue;
    seen.add(scan.scan_id);
    const progress = scan.progress?.percent;
    runs.push({
      scan_id: String(scan.scan_id), project_id: id, attack_id: String(scan.attack_id),
      attack_name: names.get(String(scan.attack_id)) || `Garak scan ${scan.scan_id}`,
      target_llm_id: scan.target_llm_id, status: scan.status,
      progress_percent: Number.isFinite(progress) && progress >= 0 && progress <= 100 ? progress : null,
      completed_probes: scan.progress?.completed_probes, total_probes: scan.progress?.total_probes,
      created_at: scan.created_at, cancel_requested: scan.cancel_requested === true,
    });
  }
  return { definitions, runs, limited: data.items.length >= 100 };
}

export async function cancelActivity(projectId, run, caps) {
  if (!canCancelGarakActivity(caps) || !run?.scan_id || String(run.project_id) !== String(projectId) ||
      !activeGarakStatus(run.status) || run.cancel_requested) {
    throw new ApiError('This scan cannot be cancelled from the selected project.', 400);
  }
  return cancelGarakScan(projectId, run.scan_id);
}
