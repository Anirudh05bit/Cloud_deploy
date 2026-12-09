from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.deployments import router as deployments_router
from app.api.projects import router as projects_router
from app.core.database import Base, engine
from app.models.deployment import Deployment
from app.models.deployment_log import DeploymentLog
from app.models.project import Project


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Lightweight forward-compatible additions for existing installations.
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS status VARCHAR(50) NOT NULL DEFAULT 'QUEUED'"))
        connection.execute(text("ALTER TABLE deployments ADD COLUMN IF NOT EXISTS service_name VARCHAR(63)"))
        connection.execute(text("ALTER TABLE deployments ADD COLUMN IF NOT EXISTS service_url VARCHAR(500)"))
    yield


app = FastAPI(
    title="CloudDeploy API",
    description="GitHub-connected Google Cloud Run deployment platform",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(projects_router)
app.include_router(deployments_router)


@app.get("/")
def root():
    return {"message": "CloudDeploy API is running"}


@app.get("/api/health")
def health():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "healthy"}
