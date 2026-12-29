/** API-aware CSV import. Upload only to a real project-scoped multipart endpoint. */
import { capabilities } from './capabilities.js';
import { ApiError } from './client.js';
const enc = value => encodeURIComponent(String(value));
export function csvEndpoint(spec) {
  const paths = spec?.paths ?? {};
  return Object.keys(paths).find(path =>
    /^\/api\/projects\/\{project_id\}\/(?:llms|connections)\/(?:import|upload)(?:-csv)?$/i.test(path) &&
    Boolean(paths[path]?.post)
  ) ?? null;
}
async function decodeCsvUtf8(file) {
  const bytes = await file.arrayBuffer();
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    throw new ApiError(
      'CSV must be UTF-8 encoded. Save the file as UTF-8 and try again.',
      400
    );
  }
}

export async function importProjectCSV(projectId, file) {
  const spec = await capabilities();
  const path = csvEndpoint(spec);
  if (!path) throw new ApiError('CSV import is currently unavailable.', 404);
  if (!file?.name?.toLowerCase().endsWith('.csv')) throw new ApiError('Choose a CSV file.', 400);
  if (file.size > 1_048_576) throw new ApiError('CSV file is larger than 1 MiB.', 413);
  const res = await fetch(path.replace('{project_id}',enc(projectId)), {method:'POST',headers:{'Content-Type':'text/csv'},body:await decodeCsvUtf8(file),credentials:'same-origin'});
  const data = await res.json().catch(()=>null);
  if (!res.ok) throw new ApiError(data?.detail || `Import failed (${res.status})`,res.status,data);
  return data;
}
