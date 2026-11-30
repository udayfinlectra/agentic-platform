# Skill: scoped-fix

Fix the problem following the approved fix plan (`fix_plan`). Change only the files listed in `fix_files`, returning each
changed file in full (a listed file that does not exist yet is created). Do not change tests unless a test file is listed in
`fix_files`; then fix only what the plan says (its setup or an expectation that contradicts the requirements), never weaken a
correct test, and keep every `test_ac_*` / `test_sec_*` test. The failing tests must pass afterwards and the other tests must
keep passing. Keep to the folders and file names in task_context.layout (or `layout` and `pytest` in `<context>`) when they
are given: code imports packages by the names that resolve against the pythonpath, never through a folder path.
