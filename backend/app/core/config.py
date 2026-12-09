from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    GITHUB_TOKEN: str | None = None
    GCP_PROJECT_ID: str | None = None
    GCP_REGION: str = "asia-south1"
    GCP_SERVICE_ACCOUNT_JSON: str | None = None
    CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT: str | None = None
    CLOUD_RUN_ALLOW_UNAUTHENTICATED: bool = True
    DEPLOYMENT_TIMEOUT_SECONDS: int = 1800

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


settings = Settings()
