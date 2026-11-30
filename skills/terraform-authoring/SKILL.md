# Skill: terraform-authoring

Use the folders and file names in task_context.layout (the `layout` in the context), never fixed paths.
Write Terraform in the folder `layout.infra_dir` (main.tf, variables.tf, outputs.tf, versions.tf); every file path starts with that folder and nothing is written outside it:
- `terraform { required_version = ">= 1.6"  required_providers { docker = { source = "kreuzwerker/docker" version = "~> 3.0" } }  backend "local" {} }` — leave the backend path out; the platform passes it at init so state stays outside the repo.
- One `docker_network` for the app.
- The application image: `docker_image` with `build { context = "${path.root}/<layout.repo_root_from_infra_dir>" dockerfile = "<layout.dockerfile>" }`: the build context is the repository root seen from the Terraform folder, and the Dockerfile path is relative to the repository root (the context also shows the Dockerfile, the compose file and the .env example of the layout).
- Every other service of the deployment view (for example a database): `docker_image` pinned to a tag (never `latest`) and a `docker_container` named exactly like the service, with its ports (`internal`/`external`), volumes, network and environment variables.
- Environment values come from variables named after the environment variable in lower case (DATABASE_URL -> `var.database_url`); any variable whose name says secret, password, token or key is `sensitive = true` with no default. The platform fills them from the project's `.env` at plan/apply time.
- Outputs: the application URL.
No cloud providers, no remote backend, no .tfvars or state files.
