# Skill: work-classification

Return the work type, a branch name of 2-5 lowercase words (the platform normalises it), a one-paragraph summary, scope in and
out, the affected modules (paths that exist in the file tree, named by the folders and file names in task_context.layout: a
component folder, or a folder or file inside one; empty for new development), risks, and questions for the tech lead. If an
existing branch already covers this need (see `overlapping_branches`), say so in risks. Choose new_development only when the
repository has no product code (placeholder READMEs and documents are not product code).
