import { ApiError, detailMessage } from './client.js';

const XML = 'application/xml';
const MAX_BYTES = 16 * 1024 * 1024;

async function request(path, options, timeoutMessage) {
  try {
    const response = await fetch(path, {...options, signal: AbortSignal.timeout(60000)});
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new ApiError(error?.detail ? detailMessage(error.detail) : `Project XML request failed (HTTP ${response.status}).`, response.status);
    }
    return response;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error.name === 'TimeoutError') throw new ApiError(timeoutMessage);
    throw new ApiError('Could not connect to the project XML service.');
  }
}

export async function importProjectXml(file) {
  if (file.size > MAX_BYTES) throw new ApiError('Project XML exceeds the 16 MiB limit.', 413);
  const response = await request('/api/projects/import-xml', {
    method: 'POST', headers: {'Content-Type': XML, Accept: 'application/json'}, body: file,
  }, 'Project import timed out. Refresh the project list before trying again.');
  const project = await response.json();
  if (typeof project?.project_id !== 'string' || !/^[1-9]\d*$/.test(project.project_id)) {
    throw new ApiError('Import did not return a project ID. Refresh the project list before trying again.');
  }
  return project;
}

export async function downloadProjectXml(projectId) {
  const id = String(projectId);
  const response = await request(`/api/projects/${encodeURIComponent(id)}/export-xml`, {
    headers: {Accept: XML}, cache: 'no-store',
  }, 'Project export timed out. Please try again.');
  if (response.headers.get('content-type')?.split(';', 1)[0].toLowerCase() !== XML) {
    throw new ApiError('The project export did not return an XML file.');
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = `PromptStrike-${id}-Project.xml`;
  try {
    document.body.append(link);
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
}
