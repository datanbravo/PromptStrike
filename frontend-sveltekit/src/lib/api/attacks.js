import { apiRequest, ApiError } from './client.js';
import { capabilities } from './capabilities.js';
const enc = id => encodeURIComponent(String(id));
const root = id => `/api/projects/${enc(id)}/attacks`;
export const listAttacks = id => apiRequest(root(id));
export const createAttack = (id, body) => apiRequest(root(id), { method: 'POST', body });

// Custom attacks run through POST .../attacks/{attack_id}/run (#55). The server sends
// the saved prompt to the attack's registered target and records the response as an
// assessment with no analyst verdict. Backend budget: 5 s connection check + 60 s generation.
export const CUSTOM_RUN_TIMEOUT_MS = 75000;
const RUN_PATH = '/api/projects/{project_id}/attacks/{attack_id}/run';

export const canRunSavedAttacks = (caps) =>
  Boolean(caps?.paths?.['/api/projects/{project_id}/attacks']?.post && caps?.paths?.[RUN_PATH]?.post);

// A failed run still returns the execution record (status, error, assessment_id) as detail.
function failedRun(error) {
  const detail = error?.details?.detail;
  return detail && typeof detail === 'object' && 'execution_status' in detail ? detail : null;
}

export const runSavedAttack = (projectId, attackId) =>
  apiRequest(`${root(projectId)}/${enc(attackId)}/run`, { method: 'POST', timeoutMs: CUSTOM_RUN_TIMEOUT_MS });

export async function runCustomAttack(projectId, target, payload) {
  const spec = await capabilities();
  if (!canRunSavedAttacks(spec))
    throw new ApiError('Assessment execution is unavailable on this server. No prompt was submitted.', 404);
  if (typeof payload?.prompt !== 'string' || !payload.prompt.trim()) throw new ApiError('A nonempty exact prompt is required.', 400);
  if (!target?.llm_id) throw new ApiError('Select a registered target before execution.', 400);
  const prompt = payload.prompt; // exact text, never trimmed
  const template = payload.source === 'template';
  const attack = await createAttack(projectId, {
    attack_name: payload.attack_name,
    prompt_input: prompt,
    configuration: {
      method: 'custom',
      target_llm_id: String(target.llm_id),
      max_tokens: payload.max_tokens ?? null,
      prompt_template: template ? prompt : null,
      saved_template_id: template ? payload.template_id ?? null : null,
      use_project_template: template && Boolean(payload.template_id),
    },
  });
  try {
    return { attack, result: await runSavedAttack(projectId, attack.attack_id) };
  } catch (error) {
    const result = failedRun(error);
    const reason = result?.error?.message ?? result?.persistence_error?.message ?? error.message;
    throw new ApiError(`Attack ${attack.attack_id} was saved, but the run did not complete: ${reason}`,
      error.status, { attack, result });
  }
}
