# Skill: data-modeling

Turn the requirements' data entities into a relational data model for the approved database.

For each entity: `name` (as in the requirements, PascalCase), `table` (snake_case plural) and `fields`:
- every table has a primary key field `id` of type `uuid` with `primary_key: true`;
- `type` from the allowed list; use `foreign_key` for references and set `references` to `<table>.id` (otherwise `references` is an empty string);
- `nullable`: false for anything the requirements say is required;
- add `created_at` / `updated_at` (`datetime`) where an audit trail or ordering is needed.

Model every entity listed in the requirements; add join tables only for many-to-many relations. Do not invent entities the requirements do not need.
