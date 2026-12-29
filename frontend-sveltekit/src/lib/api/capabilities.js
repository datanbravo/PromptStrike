import { apiRequest } from './client.js';

let cache = null;
const empty = () => ({
  known: false, attackRead: false, attackWrite: false,
  manualPrompt: false, projectDescription: false,
  templateApi: false, garakApi: false, resultsApi: false, reportApi: false,
  connectionTest: false, modelDiscovery: false, endpointWrite: false,
  notesApi: false, verdictApi: false, attackRun: false,
  availablePaths: [], paths: {}, schemas: {}
});

export function clearCapabilitiesCache() { cache = null; }

export async function capabilities(force = false) {
  if (!force && cache) return cache;
  const request = (async () => {
    try {
      const spec = await apiRequest('/openapi.json', { timeoutMs: 5500 });
      const paths = spec?.paths ?? {};
      const has = (path, method = 'get') => Boolean(paths[path]?.[method]);
      const schemas = spec.components?.schemas ?? {};
      const schemaHas = (schema, name, seen = new Set()) => {
        if (!schema || typeof schema !== 'object') return false;
        if (schema.properties && Object.prototype.hasOwnProperty.call(schema.properties, name)) return true;
        if (schema.$ref) {
          if (seen.has(schema.$ref)) return false;
          return schemaHas(schemas[schema.$ref.split('/').pop()], name, new Set([...seen, schema.$ref]));
        }
        return [...(schema.allOf ?? []), ...(schema.oneOf ?? []), ...(schema.anyOf ?? [])]
          .some((item) => schemaHas(item, name, seen));
      };
      const descriptionWrite = ['post', 'put'].every((method) => {
        const route = method === 'post' ? '/api/projects' : '/api/projects/{project_id}';
        const schema = paths[route]?.[method]?.requestBody?.content?.['application/json']?.schema;
        return schemaHas(schema, 'description');
      });
      const names = Object.keys(paths);
      return {
        known: true,
        attackRead: has('/api/projects/{project_id}/attacks'),
        attackWrite: has('/api/projects/{project_id}/attacks', 'post'),
        manualPrompt: has('/api/manual-prompt', 'post'),
        projectDescription: descriptionWrite,
        templateApi: names.some((p) => /templates?\b/i.test(p)),
        garakApi: names.some((p) => /garak/i.test(p)),
        resultsApi: names.some((p) => /\/results(\/|$)/i.test(p)),
        reportApi: names.some((p) => /\/reports?(\/|$)/i.test(p)),
        connectionTest: names.some((p) => !!paths[p].post && (/\/api\/projects\/\{project_id\}\/llms\/\{llm_id\}\/test(?:-connection)?$/i.test(p) || /\/api\/llms\/\{llm_id\}\/test(?:-connection)?$/i.test(p))),
        modelDiscovery: names.some((p) => !!paths[p].get && (/\/api\/projects\/\{project_id\}\/llms\/\{llm_id\}\/models$/i.test(p) || /\/api\/llms\/\{llm_id\}\/models$/i.test(p))),
        endpointWrite: names.some((p) => /\/endpoints$/i.test(p) && !!paths[p].post),
        notesApi: has('/api/projects/{project_id}/notes') && has('/api/projects/{project_id}/notes', 'post'),
        verdictApi: has('/api/projects/{project_id}/assessments/{assessment_id}/verdict', 'patch'),
        attackRun: has('/api/projects/{project_id}/attacks/{attack_id}/run', 'post'),
        availablePaths: names, paths, schemas: spec.components?.schemas ?? {}
      };
    } catch { return empty(); }
  })();
  cache = request;
  const result = await request;
  if (!result.known) cache = null;
  return result;
}
