LOCK TABLE projects, project_llms, prompt_templates, attacks,
    attack_configurations, assessment_results, project_results, project_reports
    IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM projects
        WHERE assessment_name IS NULL OR length(btrim(assessment_name)) = 0
           OR assessment_type IS NULL OR length(btrim(assessment_type)) = 0
           OR end_date IS NULL
    ) THEN
        RAISE EXCEPTION 'Fill assessment_name, assessment_type, and end_date on existing projects before migrating';
    END IF;
END $$;

CREATE TABLE project_id_migration_map (
    legacy_project_id UUID PRIMARY KEY,
    project_id BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL
);

INSERT INTO project_id_migration_map(legacy_project_id)
SELECT project_id FROM projects ORDER BY created_at, project_id;

CREATE TEMP TABLE project_foreign_keys ON COMMIT DROP AS
SELECT conrelid::regclass AS relation, conname AS name,
       pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE contype = 'f' AND conrelid IN (
    'project_llms'::regclass, 'prompt_templates'::regclass,
    'attacks'::regclass, 'attack_configurations'::regclass,
    'assessment_results'::regclass, 'project_results'::regclass,
    'project_reports'::regclass
);

DO $$
DECLARE entry RECORD;
BEGIN
    FOR entry IN SELECT * FROM project_foreign_keys LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', entry.relation, entry.name);
    END LOOP;
END $$;

CREATE FUNCTION pg_temp.project_bigint_id(old_id UUID) RETURNS BIGINT
LANGUAGE SQL STRICT AS $$
    SELECT project_id FROM project_id_migration_map WHERE legacy_project_id = old_id
$$;

ALTER TABLE projects ALTER COLUMN project_id DROP DEFAULT;
ALTER TABLE projects ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE projects ALTER COLUMN project_id ADD GENERATED ALWAYS AS IDENTITY;
SELECT setval(pg_get_serial_sequence('projects', 'project_id'),
              COALESCE((SELECT max(project_id) FROM projects), 1),
              EXISTS (SELECT 1 FROM projects));

ALTER TABLE project_llms ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE prompt_templates ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE attacks ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE attack_configurations ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE assessment_results ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE project_results ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);
ALTER TABLE project_reports ALTER COLUMN project_id TYPE BIGINT USING pg_temp.project_bigint_id(project_id);

DO $$
DECLARE entry RECORD;
BEGIN
    FOR entry IN SELECT * FROM project_foreign_keys LOOP
        IF entry.definition LIKE '%REFERENCES project_llms%' THEN
            -- Defer checks until commit so sibling cascades can finish.
            entry.definition := replace(entry.definition, 'ON DELETE RESTRICT',
                'ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED');
        END IF;
        EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I %s', entry.relation, entry.name, entry.definition);
    END LOOP;
END $$;

ALTER TABLE projects ADD COLUMN description TEXT;
ALTER TABLE projects ALTER COLUMN assessment_name SET NOT NULL;
ALTER TABLE projects ALTER COLUMN assessment_type SET NOT NULL;
ALTER TABLE projects ALTER COLUMN end_date SET NOT NULL;
ALTER TABLE projects ADD CHECK (length(btrim(assessment_name)) > 0);
ALTER TABLE projects ADD CHECK (length(btrim(assessment_type)) > 0);
