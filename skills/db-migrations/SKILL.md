# Skill: db-migrations

Write an Alembic migration for the component's tables in its migrations folder `layout.migrations` (the folders and file names in `task_context.layout`, e.g. `backend/app/leave/migrations/` or `db/migrations/leave/`; it is in your file scope) with `upgrade()` creating tables, keys and indexes and `downgrade()` dropping them in reverse order. Match the models exactly.
