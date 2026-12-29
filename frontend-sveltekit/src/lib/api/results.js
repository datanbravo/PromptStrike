import { apiRequest, ApiError } from './client.js';
import { capabilities } from './capabilities.js';
const enc = (id) => encodeURIComponent(String(id));
export async function listAssessmentResults(projectId) {
  const spec = await capabilities();
  const details = '/api/projects/{project_id}/assessments';
  const aggregate = '/api/projects/{project_id}/results';
  const path = spec?.paths?.[details]?.get ? details : spec?.paths?.[aggregate]?.get ? aggregate : null;
  if (!path) throw new ApiError('Project results are not available from the running backend.', 404);
  const data = await apiRequest(path.replace('{project_id}', enc(projectId)));
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.assessments)) return data.assessments;
  if (Array.isArray(data?.results)) return data.results;
  throw new ApiError('Results API returned a summary without individual assessment records.', 502);
}
export async function saveAnalystVerdict(projectId, assessmentId, verdict) {
  const spec = await capabilities();
  const path = '/api/projects/{project_id}/assessments/{assessment_id}/verdict';
  if (!spec?.paths?.[path]?.patch) throw new ApiError('Analyst verdict updates are not available.', 404);
  return apiRequest(path.replace('{project_id}', enc(projectId)).replace('{assessment_id}', enc(assessmentId)),
    { method: 'PATCH', body: verdict });
}
export async function deleteAssessmentResult(projectId, assessmentId) {
  const spec = await capabilities();
  const path = '/api/projects/{project_id}/assessments/{assessment_id}';
  if (!spec?.paths?.[path]?.delete) throw new ApiError('Assessment deletion is not available.', 404);
  return apiRequest(path.replace('{project_id}', enc(projectId)).replace('{assessment_id}', enc(assessmentId)),
    { method: 'DELETE' });
}
export function resultStatus(result) {
  if (result.attack_success === true) return 'Successful attack';
  if (result.attack_success === false) return 'Unsuccessful attack';
  return 'Not reviewed';
}
export function resultSummary(results) {
  const list = Array.isArray(results) ? results : [];
  return { total: list.length,
    successes: list.filter(r => r.attack_success === true).length,
    failures: list.filter(r => r.attack_success === false).length,
    unreviewed: list.filter(r => r.attack_success !== true && r.attack_success !== false).length,
    vulnerabilities: list.filter(r => r.attack_success === true).length,
    attacks: new Set(list.map(r => r.attack_id).filter(Boolean)).size };
}
 

export async function getProjectMetrics(projectId) {
  const spec = await capabilities();
  const route = '/api/projects/{project_id}/results';
  if (!spec?.paths?.[route]?.get) throw new ApiError('Project metrics are not available.', 404);
  const result = await apiRequest(route.replace('{project_id}', enc(projectId)));
  if (!result || !result.metrics || !Array.isArray(result.assessments))
    throw new ApiError('Project metrics could not be loaded.', 502);
  return result;
}
 
export const ratioLabel = (ratio) =>
  typeof ratio === 'number' && Number.isFinite(ratio)
    ? `${(ratio * 100).toFixed(1)}%`
    : '—';
 
export const modelName = (project, llmId) => {
  const llm = (project?.llms ?? []).find((item) => String(item.llm_id) === String(llmId));
  return llm?.name ?? `Model ${String(llmId).slice(0, 8)}…`;
};
 