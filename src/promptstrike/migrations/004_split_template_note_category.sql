ALTER TABLE prompt_templates ADD COLUMN IF NOT EXISTS template_category TEXT;

DO $$
DECLARE
    -- Match the template model's Python str.strip() whitespace rules.
    whitespace CONSTANT text := U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000';
BEGIN
    UPDATE prompt_templates
    SET template_note = NULL
    WHERE btrim(template_note, whitespace) = '';

    -- The old column can contain literal text, including text that resembles JSON.
    WITH candidates AS MATERIALIZED (
        SELECT template_id,
               CASE WHEN template_note IS JSON OBJECT
                         AND pg_input_is_valid(template_note, 'jsonb')
                    THEN template_note::jsonb END AS metadata
        FROM prompt_templates
        WHERE template_note IS NOT NULL
    )
    UPDATE prompt_templates AS t
    SET template_note = c.metadata ->> 'note',
        template_category = c.metadata ->> 'category'
    FROM candidates AS c
    WHERE t.template_id = c.template_id
      AND c.metadata IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM jsonb_each(c.metadata) AS field(key, value)
          WHERE field.key NOT IN ('note', 'category')
             OR jsonb_typeof(field.value) <> 'string'
             OR btrim(c.metadata ->> field.key, whitespace) = ''
      );

    -- Prefer the template's current note when both stores have a value.
    IF to_regclass('prompt_template_notes') IS NOT NULL THEN
        UPDATE prompt_templates AS t
        SET template_note = n.note_text
        FROM prompt_template_notes AS n
        WHERE n.template_id = t.template_id AND t.template_note IS NULL
          AND btrim(n.note_text, whitespace) <> '';

        DROP TABLE prompt_template_notes;
    END IF;
END;
$$;
