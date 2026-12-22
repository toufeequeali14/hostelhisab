from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    app_name: str = "HostelHisab"
    secret_key: str = "dev-only-change-me"
    database_url: str = f"sqlite:///{(BASE_DIR / 'hostel.db').as_posix()}"
    upload_dir: Path = BASE_DIR / "uploads"

    # Comma-separated. The org can have 1..N hostels; the seed creates one per name.
    hostel_names: str = "IBH Boys Hostel-1,IBH Boys Hostel-2,IBH Boys Hostel-3"
    org_name: str = "IBH Boys Hostels"
    owner_phone: str = "03001234567"

    # Default approval limit (PKR) for expenses/repairs; stored per org in settings JSON.
    default_approval_limit: int = 5000

    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # Demo only: show the seeded logins (with password) on the login page as tap-to-login buttons.
    # Turn OFF (DEMO_LOGINS=false) before any real hostel uses the app.
    demo_logins: bool = True

    # Session cookie: secure only when served over HTTPS (production).
    session_https_only: bool = False

    # Daily WhatsApp report: a background loop builds it at each owner's chosen time (Settings).
    report_scheduler: bool = True
    # Public address put in the report's links, e.g. https://hostelhisab-production.up.railway.app
    public_url: str = ""

    @property
    def hostel_name_list(self) -> list[str]:
        return [n.strip() for n in self.hostel_names.split(",") if n.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
