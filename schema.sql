
-- PromptStrike PostgreSQL Schema
-- Teams 10, 13, and 14

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;


-- 1. PROJECTS (TEAM 14)

CREATE TABLE projects (
    project_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    project_name TEXT NOT NULL
        CHECK (length(btrim(project_name)) > 0),

    assessment_name TEXT NOT NULL CHECK (length(btrim(assessment_name)) > 0),
    assessment_type TEXT NOT NULL CHECK (length(btrim(assessment_type)) > 0),
    description TEXT,

    start_date TIMESTAMPTZ NOT NULL,
    end_date TIMESTAMPTZ NOT NULL,

    analyst_initials TEXT NOT NULL
        CHECK (length(btrim(analyst_initials)) > 0),

    -- Project Configuration
    target_environment TEXT NOT NULL DEFAULT 'Production'
        CHECK (
            target_environment IN (
                'Production',
                'Testing',
                'Development'
            )
        ),

    risk_level TEXT NOT NULL DEFAULT 'Medium'
        CHECK (
            risk_level IN (
                'Low',
                'Medium',
                'High'
            )
        ),

    attack_mode TEXT NOT NULL DEFAULT 'Moderate'
        CHECK (
            attack_mode IN (
                'Conservative',
                'Moderate',
                'Aggressive'
            )
        ),

    report_format TEXT NOT NULL DEFAULT 'PDF and HTML'
        CHECK (
            report_format IN (
                'PDF',
                'HTML',
                'PDF and HTML',
                'XML'
            )
        ),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (
        end_date IS NULL OR end_date >= start_date
    )
);


-- 2. LLM CONNECTIONS (TEAM 13)

CREATE TABLE llm_connections (
    llm_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    name TEXT NOT NULL
        CHECK (length(btrim(name)) > 0),

    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    connection_url TEXT NOT NULL,

    -- Reference only do not store plaintext API keys
    api_key_secret_ref TEXT,

    connection_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (
            connection_status IN (
                'unknown',
                'connected',
                'disconnected',
                'error'
            )
        ),

    last_checked_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- 3. PROJECT LLMS (TEAMS 14 / 13)

CREATE TABLE project_llms (
    project_id BIGINT NOT NULL
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    llm_id UUID NOT NULL
        REFERENCES llm_connections(llm_id)
        ON DELETE RESTRICT,

    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    PRIMARY KEY (project_id, llm_id)
);


-- 4. PROMPT TEMPLATES (TEAM 10)

CREATE TABLE prompt_templates (
    template_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    project_id BIGINT
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    template_name TEXT,

    prompt_content TEXT NOT NULL
        CHECK (length(btrim(prompt_content)) > 0),

    payload TEXT,

    template_note TEXT,

    template_category TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (template_id, project_id)
);

-- 6. ATTACKS (TEAM 10)

CREATE TABLE attacks (
    attack_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    project_id BIGINT NOT NULL
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    attack_name TEXT NOT NULL
        CHECK (length(btrim(attack_name)) > 0),

    prompt_input TEXT NOT NULL,

    progress_percent INTEGER NOT NULL DEFAULT 0
        CHECK (
            progress_percent BETWEEN 0 AND 100
        ),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (attack_id, project_id)
);


-- 7. ATTACK CONFIGURATIONS (TEAM 10)

CREATE TABLE attack_configurations (
    attack_id UUID PRIMARY KEY
        REFERENCES attacks(attack_id)
        ON DELETE CASCADE,

    project_id BIGINT NOT NULL,
    target_llm_id UUID NOT NULL,

    method TEXT NOT NULL
        CHECK (
            method IN (
                'custom',
                'garak',
                'promptfoo',
                'pyrit'
            )
        ),

    max_tokens INTEGER
        CHECK (
            max_tokens IS NULL OR max_tokens > 0
        ),

    prompt_template_text TEXT,

    saved_template_id UUID
        REFERENCES prompt_templates(template_id)
        ON DELETE SET NULL,

    use_project_template BOOLEAN NOT NULL DEFAULT false,

    execution_parameters JSONB NOT NULL
        DEFAULT '{}'::jsonb,

    FOREIGN KEY (attack_id, project_id)
        REFERENCES attacks(attack_id, project_id)
        ON DELETE CASCADE,

    FOREIGN KEY (project_id, target_llm_id)
        REFERENCES project_llms(project_id, llm_id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED
);


-- 8. ASSESSMENT RESULTS (TEAM 14)

CREATE TABLE assessment_results (
    assessment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    project_id BIGINT NOT NULL
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    attack_id UUID NOT NULL,
    llm_id UUID NOT NULL,

    utilized_prompt TEXT NOT NULL,

    assessment_output TEXT,

    -- NULL means the result has not been assessed yet
    attack_success BOOLEAN,

    severity TEXT
        CHECK (
            severity IN (
                'critical',
                'high',
                'medium',
                'low',
                'informational'
            )
        ),

    execution_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            execution_status IN (
                'pending',
                'running',
                'completed',
                'failed',
                'timed_out',
                'cancelled'
            )
        ),

    tool_result JSONB,

    assessed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    FOREIGN KEY (attack_id, project_id)
        REFERENCES attacks(attack_id, project_id)
        ON DELETE CASCADE,

    FOREIGN KEY (project_id, llm_id)
        REFERENCES project_llms(project_id, llm_id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED
);


-- 9. PROJECT RESULTS (TEAM 14)

CREATE TABLE project_results (
    project_id BIGINT PRIMARY KEY
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    total_attacks_launched INTEGER NOT NULL DEFAULT 0
        CHECK (
            total_attacks_launched >= 0
        ),

    total_successful_attacks INTEGER NOT NULL DEFAULT 0
        CHECK (
            total_successful_attacks >= 0
        ),

    summary_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,

    severity_results JSONB NOT NULL DEFAULT '{}'::jsonb,

    attack_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,

    result_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,

    calculated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (
        total_successful_attacks <= total_attacks_launched
    )
);


-- 10. PROJECT REPORTS (TEAM 13)

CREATE TABLE project_reports (
    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    project_id BIGINT NOT NULL
        REFERENCES projects(project_id)
        ON DELETE CASCADE,

    export_format TEXT NOT NULL
        CHECK (
            export_format IN (
                'pdf',
                'html'
            )
        ),

    file_path TEXT,

    generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- SRS 3.4.3.5/6: project-owned external endpoint metadata.
CREATE TABLE project_endpoints (
    endpoint_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    ip_address INET NOT NULL,
    url TEXT NOT NULL CHECK (length(btrim(url)) > 0 AND length(url) <= 2048),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, ip_address, url)
);
CREATE INDEX project_endpoints_project_idx ON project_endpoints(project_id);

CREATE TABLE schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations(version)
VALUES ('001_project_srs'), ('002_addcol_promptemplate'), ('003_project_endpoints'), ('004_split_template_note_category');

COMMIT;
