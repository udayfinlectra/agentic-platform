# Skill: reproduce-bug

Write exactly one new pytest file with a test that reproduces the reported bug and FAILS on the current code because of the
bug (not because of a missing import or fixture). Put it where the folders and file names in task_context.layout say: the
file `test_file` (`test_bug_<short_name>.py` in `test_folder`, the affected component's tests folder); any helper file only
inside `allowed_test_folders`. Import the code through its package names, which resolve against the `pythonpath` folders
(e.g. `component.package`), never through a folder path. Use only modules that exist in the given files. No network calls.
Put what the test proves in `notes`.
