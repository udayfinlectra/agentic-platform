# Skill: release-notes

Write the release notes at `<context>.packaging.release_notes` (the folders and file names of the run's repository layout; `RELEASE_NOTES.md` in the platform's default layout): what the release delivers in user terms (from the URS and requirements), the requirement ids covered, known limitations, and how to run it locally from the repository root (`docker compose -f <packaging.compose> --project-directory . up --build`; plain `docker compose up` when the compose file is `compose.yaml` at the root).
