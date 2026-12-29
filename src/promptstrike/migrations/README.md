# Project SRS migration

Fresh PostgreSQL 18.6 volumes initialize the current `schema.sql`, including its
applied migration version. Existing databases require the numbered migration;
do not rerun `schema.sql` against a populated database.

`001_project_srs` implements SRS Table 3.2.2.2 and the project description field:

- Generates bigint project IDs and converts every project foreign key.
- Requires assessment name, assessment type, and end date, in addition to the
  already required name, start date, and analyst initials.
- Adds a nullable description column; previous assessment fields are preserved.
- Defers the two project-LLM composite foreign keys until transaction commit so
  project-owned cascades finish. Unlinking an LLM still in use remains prohibited.

Only project identifiers change. LLM, attack, template, assessment, and report
identifiers remain UUIDs. API project IDs are decimal strings, including values
above JavaScript's maximum safe integer. Project selection and browser requests
continue to treat IDs as opaque strings.

## Upgrade an existing PostgreSQL 16 database

This procedure applies to the root Compose deployment. Stop application writes
before exporting the PostgreSQL 16 database to a private backup. Run these
commands using the old deployment.

```bash
umask 077
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-acl --format=custom' > promptstrike-pg16.dump
docker compose stop app db
```

Use the current revision's Compose file to start PostgreSQL 18. It uses the new
`pgdata18` volume, mounted at `/var/lib/postgresql`. Confirm it is the destination
before restoring, as the restore replaces newly initialized tables.

```bash
docker compose up -d --wait db
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-acl --exit-on-error' < promptstrike-pg16.dump
```

If the restored schema uses UUID project IDs, follow [Prepare](#prepare) and
[Apply](#apply) before starting the current app. For a current schema, start it
with the following command.

```bash
docker compose up --build -d --wait app
```

Verify the API and existing projects before resuming writes. Keep the backup
and the original `pgdata` volume for recovery. Before new writes, you can
stop the current containers and restart the previous revision with its original
volume. After new writes, reconcile the data before restoring an older backup.

## Prepare

This is a coordinated breaking change with exclusive table locks. Stop writers
and arrange downtime. Complete the [PostgreSQL 16-to-18 upgrade](#upgrade-an-existing-postgresql-16-database)
first if applicable. Keep a private logical backup of the database and
record the old application revision before changing the schema.

Inspect missing required metadata using the previous schema:

```sql
SELECT project_id, project_name, assessment_name, assessment_type, end_date
FROM projects
WHERE assessment_name IS NULL OR length(btrim(assessment_name)) = 0
   OR assessment_type IS NULL OR length(btrim(assessment_type)) = 0
   OR end_date IS NULL;
```

Have the analyst supply genuine values using the previous UI/API. The migration
fails before changing data if any values remain missing; it does not invent
assessment information or end dates.

## Apply

With PostgreSQL running and the target `DATABASE_URL` in your private `.env`:

```sh
PYTHONPATH=src .venv/bin/python -m promptstrike.migrate
```

For Docker, stop the app, build the new image, apply the migration in a one-off
container, then start the app only if the migration succeeds:

```sh
docker compose stop app
docker compose build app
docker compose run --rm --no-deps app python -m promptstrike.migrate
docker compose up -d --wait app
```

The runner serializes migration execution and commits the schema, ID mapping,
data conversion, and version together. Failure rolls back the entire operation.
Rerunning an applied migration is a no-op. A fresh schema is already marked as
applied and is also a no-op.

## Verify and recover

Run the API and browser regression commands in `frontend-sveltekit/README.md`. Confirm
existing project values, linked LLMs, configurations, results, and reports before
resuming writes. Legacy external references can be translated using:

```sql
SELECT legacy_project_id, project_id FROM project_id_migration_map;
```

The mapping exists on migrated databases and is retained after project deletion.
Clients must update saved project references; UUID project URLs stop working.

The committed migration is intentionally irreversible: newly created bigint IDs
have no old UUID. Before resuming writes, rollback means restoring the verified
backup to a separate database and deploying the previous app against it. After
new writes, reconcile that data before restoration; do not overwrite a live
database or drop volumes as a rollback shortcut.
