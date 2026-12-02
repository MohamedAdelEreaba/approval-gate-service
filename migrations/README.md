# Database migrations (Alembic)

Schema is managed with Alembic. In dev/SQLite/tests the app also runs
`create_all()` on startup (`AUTO_CREATE_TABLES=true`), which is convenient but
never *alters* an existing table. For a long-lived database, use migrations.

## Production

```bash
AUTO_CREATE_TABLES=false        # let Alembic own the schema
alembic upgrade head            # apply migrations (run before starting the app)
```

The database URL comes from `DATABASE_URL` (read by `migrations/env.py`), so the
same environment the app uses drives migrations.

## First switch from a create_all'd database

If you have an existing database that was built by `create_all()` (e.g. the demo),
tell Alembic it's already at the baseline instead of re-creating the tables:

```bash
alembic stamp head
```

## Making a change

1. Edit the models in `app/models.py`.
2. Autogenerate a migration:
   ```bash
   alembic revision --autogenerate -m "describe the change"
   ```
3. **Review** the generated file in `migrations/versions/` — autogenerate is a
   draft, not gospel (it misses some server-default and type changes).
4. Apply it: `alembic upgrade head`.

`env.py` uses `render_as_batch=True`, so migrations work on SQLite too (which
cannot `ALTER` much) by rebuilding the table.

## Handy commands

```bash
alembic current            # what revision the DB is at
alembic history            # the migration chain
alembic downgrade -1       # roll back one revision
```
