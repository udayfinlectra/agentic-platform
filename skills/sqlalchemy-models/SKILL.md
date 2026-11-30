# Skill: sqlalchemy-models

Write the SQLAlchemy 2 models for the tables the component owns, from the architecture data model, in `<layout.code><layout.files.models>` (the folders and file names in `task_context.layout`; `models.py` when it gives none; when that file is in a sub-folder such as `repository/`, give the sub-folder an `__init__.py`). Use `Mapped[...]` annotations, UUID primary keys, and foreign keys and nullability exactly as the data model states. Import other code of the component through its package `layout.package`. No business logic.
