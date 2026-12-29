import { apiRequest, ApiError } from './client.js';

const encode = x => encodeURIComponent(String(x));
const candidates = ['/api/projects/{project_id}/report', '/api/projects/{project_id}/reports/latest'];
const exportCandidates = ['/api/projects/{project_id}/report/export', '/api/projects/{project_id}/reports/export'];
const availablePath = (caps, routes) => routes.find(route => Boolean(caps?.paths?.[route]?.get));
export const canReadReport = caps => Boolean(availablePath(caps, candidates));
export const canExportReport = caps => Boolean(availablePath(caps, exportCandidates));

export async function getOfficialReport(projectId, caps) {
  const path = availablePath(caps, candidates);
  if (!path) throw new ApiError('Report generation is unavailable.', 404);
  const report = await apiRequest(path.replace('{project_id}', encode(projectId)));
  if (!report?.report_id || !/^[a-f0-9]{64}$/.test(report.revision ?? '') ||
      String(report.project?.project_id) !== String(projectId) || !Array.isArray(report.project?.llms) ||
      !Array.isArray(report.assessments) || !report.metrics || !report.summary) {
    throw new ApiError('The report service returned an incomplete report.', 502);
  }
  return report;
}

export async function exportOfficialReport(projectId, format, caps, revision) {
  const output = String(format).toLowerCase();
  if (!['html', 'xml'].includes(output)) throw new ApiError('Use Print / Save as PDF for PDF output.', 400);
  const path = availablePath(caps, exportCandidates);
  if (!path) throw new ApiError('Report export is unavailable.', 404);
  const target = `${path.replace('{project_id}', encode(projectId))}?format=${output}&revision=${encode(revision)}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch(target, { signal: controller.signal, cache: 'no-store' });
    if (!response.ok) {
      const message = response.status === 409
        ? 'Project evidence changed. Refresh the report before exporting.' : `Export failed (HTTP ${response.status}).`;
      throw new ApiError(message, response.status);
    }
    const mime = response.headers.get('content-type') || '';
    const expected = output === 'xml' ? 'application/xml' : 'text/html';
    if (!mime.toLowerCase().includes(expected)) throw new ApiError('The export service returned an unexpected file type.', 502);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    try {
      link.href = url;
      link.download = `PromptStrike-${String(projectId).replace(/[^0-9]/g, '')}-Report.${output}`;
      document.body.appendChild(link);
      link.click();
    } finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000); }
  } catch (e) {
    if (e?.name === 'AbortError') throw new ApiError('Report export timed out. Please try again.');
    throw e;
  } finally { clearTimeout(timer); }
}
