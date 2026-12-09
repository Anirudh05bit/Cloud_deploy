import json
import logging
import os
import re
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.deployment import Deployment
from app.models.deployment_log import DeploymentLog
from app.models.project import Project
from app.services.github_service import parse_github_url

logger = logging.getLogger(__name__)


def add_log(db: Session, deployment_id: int, stage: str, message: str, level: str = "INFO"):
    db.add(DeploymentLog(
        deployment_id=deployment_id,
        stage=stage,
        level=level,
        message=message[-12000:],
    ))
    db.commit()


def run_command(command: list[str], *, timeout: int, env: dict[str, str]) -> str:
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    return (result.stdout + "\n" + result.stderr).strip()


def process_deployment(deployment_id: int):
    db = SessionLocal()
    credential_path = None
    try:
        deployment = db.query(Deployment).filter(Deployment.id == deployment_id).first()
        if deployment is None or deployment.status != "QUEUED":
            return

        project = db.query(Project).filter(Project.id == deployment.project_id).first()
        if project is None:
            raise RuntimeError("The project for this deployment no longer exists.")
        if not settings.GCP_PROJECT_ID:
            raise RuntimeError("GCP_PROJECT_ID is not configured on the CloudDeploy backend.")
        
        owner, repo = parse_github_url(project.repository_url)
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if settings.GITHUB_TOKEN:
            headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"

        deployment.status = "CLONING"
        deployment.started_at = datetime.utcnow()
        db.commit()
        add_log(db, deployment_id, "VALIDATION", f"Preparing {owner}/{repo} branch {project.branch} for Cloud Run in {project.region}.")

        with httpx.Client(timeout=90.0, headers=headers, follow_redirects=True) as client:
            commit_response = client.get(
                f"https://api.github.com/repos/{owner}/{repo}/commits",
                params={"sha": project.branch, "per_page": 1},
            )
            commit_response.raise_for_status()
            commits = commit_response.json()
            if not commits:
                raise RuntimeError(f"No commits found on branch '{project.branch}'.")
            commit_sha = commits[0]["sha"]
            deployment.commit_hash = commit_sha
            db.commit()

            archive_response = client.get(
                f"https://api.github.com/repos/{owner}/{repo}/tarball/{commit_sha}"
            )
            archive_response.raise_for_status()
            archive_bytes = archive_response.content

        with tempfile.TemporaryDirectory(prefix="clouddeploy-") as temporary:
            root = Path(temporary)
            archive_path = root / "source.tar.gz"
            archive_path.write_bytes(archive_bytes)
            source_dir = root / "source"
            source_dir.mkdir()
            with tarfile.open(archive_path, "r:gz") as archive:
                archive.extractall(source_dir, filter="data")
            entries = list(source_dir.iterdir())
            if len(entries) != 1 or not entries[0].is_dir():
                raise RuntimeError("GitHub returned an unexpected source archive.")
            repository_dir = entries[0]
            if not (repository_dir / "Dockerfile").exists():
                raise RuntimeError("Cloud Run deployments currently require a Dockerfile at the repository root.")

            deployment.status = "BUILDING"
            db.commit()
            add_log(db, deployment_id, "BUILD", f"Source downloaded at commit {commit_sha[:12]}. Starting Cloud Build via gcloud run deploy --source.")

            env = os.environ.copy()
            env["CLOUDSDK_CORE_DISABLE_PROMPTS"] = "1"
            if settings.GCP_SERVICE_ACCOUNT_JSON:
                credentials = json.loads(settings.GCP_SERVICE_ACCOUNT_JSON)
                credential_file = root / "gcp-service-account.json"
                credential_file.write_text(json.dumps(credentials), encoding="utf-8")
                credential_file.chmod(0o600)
                credential_path = str(credential_file)
                run_command(
                    ["gcloud", "auth", "activate-service-account", "--key-file", credential_path, "--project", settings.GCP_PROJECT_ID],
                    timeout=120,
                    env=env,
                )
                add_log(db, deployment_id, "AUTH", "Authenticated using the configured service account key.")
            else:
                run_command(
                    ["gcloud", "config", "set", "project", settings.GCP_PROJECT_ID],
                    timeout=60,
                    env=env,
                )
                add_log(db, deployment_id, "AUTH", "Using the Cloud Run backend service identity (Application Default Credentials).")

            service_name = f"clouddeploy-{project.id}-{deployment.id}"
            deploy_command = [
                "gcloud", "run", "deploy", service_name,
                "--source", str(repository_dir),
                "--project", settings.GCP_PROJECT_ID,
                "--region", project.region or settings.GCP_REGION,
                "--platform", "managed",
                "--quiet",
                "--port", "8080",
            ]
            if settings.CLOUD_RUN_ALLOW_UNAUTHENTICATED:
                deploy_command.append("--allow-unauthenticated")
            else:
                deploy_command.append("--no-allow-unauthenticated")
            if settings.CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT:
                deploy_command.extend(["--service-account", settings.CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT])

            deployment.status = "DEPLOYING"
            db.commit()
            output = run_command(
                deploy_command,
                timeout=settings.DEPLOYMENT_TIMEOUT_SECONDS,
                env=env,
            )
            add_log(db, deployment_id, "CLOUD_RUN", output or "Cloud Run deployment command completed.")

            url_match = re.search(r"https://[a-zA-Z0-9.-]+\.run\.app", output)
            service_url = url_match.group(0) if url_match else None
            deployment.service_name = service_name
            deployment.service_url = service_url
            deployment.status = "HEALTH_CHECK"
            db.commit()

            ready_output = run_command(
                ["gcloud", "run", "services", "describe", service_name,
                 "--project", settings.GCP_PROJECT_ID, "--region", project.region or settings.GCP_REGION,
                 "--format=json"],
                timeout=60,
                env=env,
            )
            service_details = json.loads(ready_output)
            ready_condition = next(
                (condition for condition in service_details.get("status", {}).get("conditions", [])
                 if condition.get("type") == "Ready"),
                {},
            )
            if ready_condition.get("status") != "True":
                reason = ready_condition.get("message") or ready_condition.get("reason") or "unknown"
                raise RuntimeError(f"Cloud Run service did not become Ready: {reason}")
            if service_url and settings.CLOUD_RUN_ALLOW_UNAUTHENTICATED:
                health = httpx.get(service_url, timeout=30.0, follow_redirects=True)
                add_log(db, deployment_id, "HEALTH_CHECK", f"HTTP {health.status_code} from {service_url}.")
                health.raise_for_status()
            else:
                add_log(db, deployment_id, "HEALTH_CHECK", "Cloud Run reports Ready. HTTP probe skipped because the service is private or its URL was not returned.")

            deployment.status = "SUCCESS"
            deployment.completed_at = datetime.utcnow()
            db.commit()
            add_log(db, deployment_id, "COMPLETE", f"Cloud Run service {service_name} deployed successfully.")

    except Exception as exc:
        db.rollback()
        logger.exception("Deployment %s failed", deployment_id)
        try:
            deployment = db.query(Deployment).filter(Deployment.id == deployment_id).first()
            if deployment is not None:
                deployment.status = "FAILED"
                deployment.completed_at = datetime.utcnow()
                db.commit()
                add_log(db, deployment_id, "ERROR", f"{type(exc).__name__}: {exc}", level="ERROR")
        except Exception:
            db.rollback()
            logger.exception("Could not save failure status for deployment %s", deployment_id)
    finally:
        if credential_path:
            try:
                Path(credential_path).unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove temporary Google credentials file.")
        db.close()
