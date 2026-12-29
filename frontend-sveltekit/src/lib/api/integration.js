import { apiRequest, ApiError } from './client.js';
import { capabilities } from './capabilities.js';
import { diagnoseConnection } from '../policy.js';

const encode = (x) => encodeURIComponent(String(x));
const projectPrefix = (id) => `/api/projects/${encode(id)}`;

// Only invoke an operation when it is present in the live OpenAPI document.
function resolveOperation(spec, patterns, method) {
  const matching = Object.keys(spec?.paths ?? {}).find((path) =>
    patterns.some((pattern) => pattern.test(path)) && !!spec.paths[path][method]
  );
  return matching ?? null;
}

function fill(path, { projectId, llmId, scanId, templateId } = {}) {
  return path
    .replace(/\{(?:project_id|projectId|id)\}/g, () => encode(projectId))
    .replace(/\{(?:llm_id|llmId|connection_id)\}/g, () => encode(llmId))
    .replace(/\{(?:scan_id|scanId)\}/g, () => encode(scanId))
    .replace(/\{(?:template_id|templateId)\}/g, () => encode(templateId));
}

function operation(spec, patterns, method, data) {
  const path = resolveOperation(spec, patterns, method);
  if (!path) throw new ApiError('This operation is currently unavailable.', 404);
  return fill(path, data);
}

export async function testConnection(projectId, llmId, apiKey = '') {
  const spec = await capabilities();
  const patterns = [
    /\/api\/projects\/\{project_id\}\/llms\/\{llm_id\}\/test(?:-connection)?$/i,
    /\/api\/llms\/\{llm_id\}\/test(?:-connection)?$/i
  ];
  const path = operation(spec, patterns, 'post', { projectId, llmId });
  const key = apiKey.trim();
  try {
    const result = await apiRequest(path, {
      method: 'POST', timeoutMs: 25000,
      ...(key ? { body: { api_key: key } } : {})
    });
    return { ...result, diagnosis: diagnoseConnection(result) };
  } catch (error) {
    throw new ApiError(diagnoseConnection(error.details, error.status), error.status, error.details);
  }
}

export async function discoverModels(projectId, llmId) {
  const spec = await capabilities();
  const path = operation(spec, [
    /\/api\/projects\/\{project_id\}\/llms\/\{llm_id\}\/models$/i,
    /\/api\/llms\/\{llm_id\}\/models$/i
  ], 'get', { projectId, llmId });
  const result = await apiRequest(path);
  const models = Array.isArray(result) ? result : result?.models ?? result?.data ?? [];
  return models.map((item) => typeof item === 'string' ? item : item?.name ?? item?.model ?? item?.id).filter(Boolean);
}

export async function getTemplates(projectId) {
  const caps = await capabilities();
  const path = operation(caps, [
    /\/api\/projects\/\{project_id\}\/templates$/i,
    /\/api\/templates$/i
  ], 'get', { projectId });
  const result = await apiRequest(path);
  const items = Array.isArray(result) ? result : result?.templates ?? [];
  return items.map((entry) => {
    const content = entry.prompt_content ?? {};
    return { ...entry, name: content.template_name ?? entry.name ?? null,
      prompt_content: typeof content === 'string' ? content : content.content ?? '',
      payloads: content.payload ?? [],
      notes: content.template_note ?? '',
      category: content.template_category ?? '' };
  });
}

export async function saveTemplate(projectId, template) {
  const caps = await capabilities();
  const path = operation(caps, [
    /\/api\/projects\/\{project_id\}\/templates$/i
  ], 'post', { projectId });
  return apiRequest(path, { method: 'POST', body: template });
}

export async function updateTemplate(projectId, templateId, template) {
  const caps = await capabilities();
  const path = operation(caps, [
    /\/api\/projects\/\{project_id\}\/templates\/\{template_id\}$/i
  ], 'put', { projectId, templateId });
  return apiRequest(path, { method: 'PUT', body: template });
}

export async function deleteTemplate(projectId, templateId) {
  const caps = await capabilities();
  const path = operation(caps, [
    /\/api\/projects\/\{project_id\}\/templates\/\{template_id\}$/i
  ], 'delete', { projectId, templateId });
  return apiRequest(path, { method: 'DELETE' });
}

// SRS 3.4.3.5-6 and 3.4.3.9-10: optional Team 13/14 integration points.
export async function listEndpoints(projectId) {
  const spec = await capabilities();
  const path = operation(spec, [/\/api\/projects\/\{project_id\}\/endpoints$/i], 'get', { projectId });
  return apiRequest(path);
}
export async function addEndpoint(projectId, input) {
  const spec = await capabilities();
  const path = operation(spec, [/\/api\/projects\/\{project_id\}\/endpoints$/i], 'post', { projectId });
  return apiRequest(path, { method: 'POST', body: input });
}

export async function listProjectLLMs(projectId) {
  const spec = await capabilities();
  const path = resolveOperation(spec, [/\/api\/projects\/\{project_id\}\/llms$/i], 'get');
  if (!path) return null;
  return apiRequest(fill(path, { projectId }));
}

export async function createProjectLLM(projectId, payload) {
  const spec = await capabilities();
  const path = operation(spec, [/\/api\/projects\/\{project_id\}\/llms$/i], 'post', { projectId });
  return apiRequest(path, { method: 'POST', body: payload });
}

// Update an existing LLM connection without deleting or recreating it.
export async function updateProjectLLM(projectId, llmId, payload) {
  const spec = await capabilities();
  const path = operation(
    spec,
    [/\/api\/projects\/\{project_id\}\/llms\/\{llm_id\}$/i],
    'put',
    { projectId, llmId }
  );
  return apiRequest(path, { method: 'PUT', body: payload });
}

export function hasVerifiedGarakContract(caps) {
  // A named Garak route alone is insufficient. This interface requires
  // the exact scan lifecycle routes, with the backend team confirming schemas.
  const paths = caps?.paths ?? {};
  return Boolean(
    paths['/api/projects/{project_id}/garak/scans']?.post &&
    paths['/api/projects/{project_id}/garak/scans/{scan_id}']?.get
  );
}

export async function createGarakScan(projectId, data) {
  const caps = await capabilities();
  if (!hasVerifiedGarakContract(caps)) throw new ApiError('Garak lifecycle API is not integrated.', 404);
  return apiRequest(`${projectPrefix(projectId)}/garak/scans`, { method: 'POST', body: data, timeoutMs: 30000 });
}
export async function getGarakScan(projectId, scanId) {
  const caps = await capabilities();
  if (!hasVerifiedGarakContract(caps)) throw new ApiError('Garak lifecycle API is not integrated.', 404);
  return apiRequest(`${projectPrefix(projectId)}/garak/scans/${encode(scanId)}`, { timeoutMs: 20000 });
}

// Prefer per-LLM operations when Team 13 exposes them: do not rewrite project
// metadata just to add or remove a connection.
export function canCreateLLMIndependently(caps) {
  return Boolean(caps?.paths?.['/api/projects/{project_id}/llms']?.post);
}
export function canRemoveLLMIndependently(caps) {
  return Boolean(caps?.paths?.['/api/projects/{project_id}/llms/{llm_id}']?.delete);
}
export async function removeProjectLLM(projectId, llmId) {
  const caps = await capabilities();
  if (!canRemoveLLMIndependently(caps)) throw new ApiError('Dedicated LLM removal route is not available.', 404);
  return apiRequest(`/api/projects/${encode(projectId)}/llms/${encode(llmId)}`, { method: 'DELETE' });
}

