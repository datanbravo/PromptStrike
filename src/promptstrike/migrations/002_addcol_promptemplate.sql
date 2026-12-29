-- Keep existing template content, IDs, and note records while adding optional fields.
ALTER TABLE prompt_templates
    ADD COLUMN IF NOT EXISTS template_name TEXT,
    ADD COLUMN IF NOT EXISTS payload TEXT,
    ADD COLUMN IF NOT EXISTS template_note TEXT;
