import { apiRequest } from "./client.js";

export const listProjects = () => apiRequest("/api/projects");
export const getProject = (id) =>
  apiRequest(`/api/projects/${encodeURIComponent(String(id))}`);
export const createProject = (data) =>
  apiRequest("/api/projects", { method: "POST", body: data });
export const updateProject = (id, data) =>
  apiRequest(`/api/projects/${encodeURIComponent(String(id))}`, {
    method: "PUT",
    body: data,
  });
export const deleteProject = (id) =>
  apiRequest(`/api/projects/${encodeURIComponent(String(id))}`, {
    method: "DELETE",
  });
export const getProjectLLMs = async (id) => (await getProject(id)).llms ?? [];

export function projectPayload(project, overrides = {}) {
  return {
    project_name: project.project_name ?? "",
    assessment_name: project.assessment_name ?? "",
    assessment_type: project.assessment_type ?? "CVI",
    analyst_initials: project.analyst_initials ?? "",
    start_date: project.start_date,
    end_date: project.end_date,
    target_environment: project.target_environment ?? "Testing",
    risk_level: project.risk_level ?? "Medium",
    attack_mode: project.attack_mode ?? "Moderate",
    report_format: project.report_format ?? "PDF and HTML",
    ...(Object.prototype.hasOwnProperty.call(project, "description")
      ? { description: project.description }
      : {}),
    ...overrides,
  };
}

export function safeSnapshot(project) {
  const {
    project_id,
    project_name,
    description,
    assessment_name,
    assessment_type,
    analyst_initials,
    start_date,
    end_date,
    target_environment,
    risk_level,
    attack_mode,
    report_format,
    created_at,
  } = project;
  return {
    export_type: "project-metadata-only",
    export_time: new Date().toISOString(),
    warning:
      "Metadata only. Not an importable project or a full assessment export.",
    project: {
      project_id,
      project_name,
      description,
      assessment_name,
      assessment_type,
      analyst_initials,
      start_date,
      end_date,
      target_environment,
      risk_level,
      attack_mode,
      report_format,
      created_at,
      llms: (project.llms ?? []).map(
        ({ name, provider, model, connection_status }) => ({
          name,
          provider,
          model,
          connection_status: connection_status ?? "unknown",
        }),
      ),
    },
  };
}

export function downloadMetadata(project) {
  const content = JSON.stringify(safeSnapshot(project), null, 2);
  const url = URL.createObjectURL(
    new Blob([content], { type: "application/json" }),
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${String(project.project_name || "project")
    .replace(/[^a-z0-9_-]/gi, "-")
    .slice(0, 60)}-metadata.json`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
