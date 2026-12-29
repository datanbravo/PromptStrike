-- SRS 3.4.3.5 / 3.4.3.6, scoped to each project and deleted with it.
CREATE TABLE project_endpoints (
    endpoint_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    ip_address INET NOT NULL,
    url TEXT NOT NULL CHECK (length(btrim(url)) > 0 AND length(url) <= 2048),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, ip_address, url)
);
CREATE INDEX project_endpoints_project_idx ON project_endpoints(project_id);
