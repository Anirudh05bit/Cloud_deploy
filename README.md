# CloudDeploy

CloudDeploy connects GitHub repositories to Google Cloud Run. The platform consists of a React/Vite frontend, FastAPI backend, and PostgreSQL database.

## Stack

- React 19, Vite, Tailwind CSS, Nginx
- FastAPI, SQLAlchemy, PostgreSQL
- Docker and Docker Compose
- GitHub REST API for repository inspection and source archives
- Google Cloud CLI, Cloud Build, and Cloud Run for deployments

## Run locally

1. Install Docker Desktop / Docker Engine with the Compose plugin.
2. Copy `.env.example` to `.env`.
3. Set a strong `POSTGRES_PASSWORD` in `.env`.
4. Run:

   ```bash
   docker compose up --build
   ```

5. Open the frontend at http://localhost:8080 and the API docs at http://localhost:8000/docs.

The frontend is built with `VITE_API_URL=http://localhost:8000` by default. If you change the backend host/port, update `VITE_API_URL` and rebuild the frontend.

## Configure Google Cloud Run deployments

Create or select a Google Cloud project, enable billing, and enable these APIs:

- Cloud Run
- Cloud Build
- Artifact Registry

The CloudDeploy backend must run with a Google Cloud service account that can:
- deploy and inspect Cloud Run services (`roles/run.admin`)
- submit Cloud Build builds (`roles/cloudbuild.builds.editor`)
- act as the runtime service account used by deployed services (`roles/iam.serviceAccountUser`)

Attach that service account as the Cloud Run runtime identity for the `clouddeploy-api` service. This is preferred over storing a long-lived service-account key. For local Docker deployments, you may instead set `GCP_SERVICE_ACCOUNT_JSON` to a one-line service account JSON key. Set `GCP_PROJECT_ID` and optionally `GCP_REGION` (default `asia-south1`). Set `CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT` to the service account that each connected project should run as; if omitted, Cloud Run uses its default service identity. The CloudDeploy backend identity must have `roles/iam.serviceAccountUser` on that target runtime service account.

For private GitHub repositories, configure a fine-grained `GITHUB_TOKEN` with repository Contents: Read permission. Public repositories can be inspected without it.

## Deploy CloudDeploy itself from GitHub Actions

The workflow at `.github/workflows/deploy-cloud-run.yml` deploys the API and web frontend as two Cloud Run services when changes are pushed to `main`.

Configure the following GitHub repository settings:

### Actions secrets

- `GCP_PROJECT_ID`: Google Cloud project ID.
- `GCP_DEPLOY_SA_KEY`: JSON key for a CI deployer service account. Grant it Artifact Registry Writer, Cloud Run Admin, and Service Account User on the runtime identity.
- `DATABASE_URL`: SQLAlchemy-compatible PostgreSQL URL for a managed database reachable from Cloud Run, e.g. Cloud SQL using a supported connection strategy.
- `GITHUB_TOKEN`: GitHub fine-grained token with Contents: Read for private repositories (optional for public-only use; create the Secret Manager secret if using the workflow unchanged).

### Actions variables

- `GCP_REGION`: Cloud Run region; defaults to `asia-south1`.
- `GCP_RUNTIME_SERVICE_ACCOUNT`: optional email of the service account attached to `clouddeploy-api` and passed to the deployment worker as the target service identity. If omitted, Cloud Run uses its default service identity; grant that identity the worker permissions below.

Create the `DATABASE_URL` Secret Manager secret and grant the Cloud Run runtime service account permission to access it. If private repositories are needed, also create a `GITHUB_TOKEN` secret; the workflow attaches it automatically when present. The backend runtime identity needs `roles/run.admin`, `roles/cloudbuild.builds.editor`, and `roles/iam.serviceAccountUser` so it can launch Cloud Run deployments and Cloud Build. The CI deployer identity must also be allowed to attach the runtime service account.

For production, use Cloud SQL (or another managed PostgreSQL service) and configure network connectivity / Cloud SQL integration for the backend service. Do not use the Compose database container as a production database.

## Deploy a connected GitHub project

1. Add a project in the CloudDeploy UI with its GitHub repository URL and branch.
2. For a source repository to be deployed by the current Cloud Run worker, add a root-level `Dockerfile` that builds a container listening on the port provided by the `PORT` environment variable (Cloud Run defaults to 8080).
3. Ensure the project region is enabled for Cloud Run in your Google Cloud project.
4. Open the project and click **Deploy**. CloudDeploy downloads the selected GitHub commit, invokes `gcloud run deploy --source`, records the Cloud Build / Cloud Run output in deployment logs, and stores the service URL when available.
5. The worker's Cloud Run runtime identity needs the permissions described above. The worker uses the GitHub token for private source archives and the attached Google Cloud identity by default.

Each deployment is a separate Cloud Run service named `clouddeploy-<project-id>-<deployment-id>`. Configure any app-specific runtime environment variables and secrets in the target service before using it for production workloads.

## Important production notes

- The current API does not yet implement user authentication or authorization. Do not expose it to untrusted users or store sensitive project data until authentication and tenant isolation are added.
- Use Secret Manager for database credentials and GitHub tokens. Never commit `.env`, service-account keys, or application secrets.
- A deployment worker currently runs as a FastAPI background task. For high-volume or mission-critical deployments, move work to Cloud Tasks / Pub/Sub and a separately scaled worker.
- Database schema compatibility currently uses lightweight startup ALTER TABLE statements. Add formal Alembic migrations before evolving the schema further.
- Private Cloud Run services cannot be probed with an anonymous HTTP health request; CloudDeploy verifies the Cloud Run Ready condition instead.
