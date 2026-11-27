# Skill: terraform-authoring

Write Terraform under `infra/` (main.tf, variables.tf, outputs.tf, versions.tf):
- `terraform { required_version = ">= 1.6"  required_providers { docker = { source = "kreuzwerker/docker" version = "~> 3.0" } }  backend "local" {} }` — leave the backend path out; the platform passes it at init so state stays outside the repo.
- One `docker_network` for the app.
- The application image: `docker_image` with `build { context = "${path.root}/.." }` from the repo's Dockerfile.
- Every other service of the deployment view (for example a database): `docker_image` pinned to a tag (never `latest`) and a `docker_container` named exactly like the service, with its ports (`internal`/`external`), volumes, network and environment variables.
- Environment values come from variables named after the environment variable in lower case (DATABASE_URL -> `var.database_url`); any variable whose name says secret, password, token or key is `sensitive = true` with no default. The platform fills them from the project's `.env` at plan/apply time.
- Outputs: the application URL.
No cloud providers, no remote backend, no .tfvars or state files.
