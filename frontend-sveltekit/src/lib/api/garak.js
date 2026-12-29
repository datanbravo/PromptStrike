import { apiRequest } from './client.js';
import { createAttack } from './attacks.js';

const root = (projectId) => `/api/projects/${encodeURIComponent(String(projectId))}`;
const scans = (projectId) => `${root(projectId)}/garak/scans`;

export const activeGarakStatus = (status) => status === 'queued' || status === 'running';

export const listGarakProbes = (projectId) => apiRequest(`${root(projectId)}/garak/probes`);

export const createGarakAttack = (projectId, targetId, name, maxTokens) =>
  createAttack(projectId, {
    attack_name: name,
    // Garak's actual prompts come from its probes, not this saved Attack field.
    prompt_input: '',
    configuration: {
      method: 'garak', target_llm_id: String(targetId), max_tokens: maxTokens
    }
  });

export const startGarakScan = (projectId, attackId, settings) =>
  apiRequest(scans(projectId), {
    method: 'POST', body: { attack_id: attackId, ...settings }, timeoutMs: 30000
  });

export const getGarakScan = (projectId, scanId) =>
  apiRequest(`${scans(projectId)}/${encodeURIComponent(String(scanId))}`);

export const getGarakResults = (projectId, scanId, { offset = 0, revision } = {}, signal) => {
  const query = new URLSearchParams({ limit: '10', offset: String(offset) });
  if (revision) query.set('revision', revision);
  return apiRequest(`${scans(projectId)}/${encodeURIComponent(String(scanId))}/results?${query}`, { signal });
};

export const listGarakScans = (projectId) => apiRequest(scans(projectId));

export const cancelGarakScan = (projectId, scanId) =>
  apiRequest(`${scans(projectId)}/${encodeURIComponent(String(scanId))}/cancel`,
    { method: 'POST' });

const publicationPath = (projectId, scanId) =>
  `${scans(projectId)}/${encodeURIComponent(String(scanId))}/publication`;

export const getGarakPublication = (projectId, scanId) =>
  apiRequest(publicationPath(projectId, scanId));

export const retryGarakPublication = (projectId, scanId, operatorToken) =>
  apiRequest(`${publicationPath(projectId, scanId)}/retry`, {
    method: 'POST', headers: { 'X-PromptStrike-Operator-Token': operatorToken }
  });

export const garakNeedsPolling = (scan) => activeGarakStatus(scan?.status) ||
  ['pending', 'publishing'].includes(scan?.publication?.state);

export const publicationVersion = (scan) => JSON.stringify([
  scan?.scan_id, scan?.publication?.state, scan?.publication?.saved_count,
  scan?.publication?.assessment_ids ?? []
]);

// Job memory disappears on restart; terminal publication artifacts survive.
export async function readGarakRun(projectId, scanId) {
  try { return await getGarakScan(projectId, scanId); }
  catch (error) {
    if (error.status !== 404) throw error;
    const { publication } = await getGarakPublication(projectId, scanId);
    return { scan_id: scanId, project_id: String(projectId), status: 'unavailable',
      restored: true, publication };
  }
}
