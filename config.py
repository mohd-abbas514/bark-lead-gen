import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent


class Settings:
    # API Credentials
    GOOGLE_API_KEY: str = os.getenv("GOOGLE_API_KEY", "")
    TAVILY_API_KEY: str = os.getenv("TAVILY_API_KEY", "")
    COMPANIES_HOUSE_API_KEY: str = os.getenv("COMPANIES_HOUSE_API_KEY", "")
    GOOGLE_SHEET_WEBHOOK_URL: str = os.getenv("GOOGLE_SHEET_WEBHOOK_URL", "")

    # ADK / Gemini Models
    EXTRACTOR_MODEL: str = os.getenv("EXTRACTOR_MODEL", "gemini-3.8-flash")
    DISCOVERY_MODEL: str = os.getenv("DISCOVERY_MODEL", "gemini-3.8-flash")
    JUDGE_MODEL: str = os.getenv("JUDGE_MODEL", "gemini-3.8-flash")
    # EXTRACTOR_MODEL: str = os.getenv("EXTRACTOR_MODEL", "gemini-3.6-flash")
    # DISCOVERY_MODEL: str = os.getenv("DISCOVERY_MODEL", "gemini-3.6-flash")
    # JUDGE_MODEL: str = os.getenv("JUDGE_MODEL", "gemini-3.6-flash")
    

    # Data & State Paths
    RAW_INPUT_PATH: Path = BASE_DIR / "data" / "input" / "scraped_all_leads.json"
    STATE_DB_PATH: Path = BASE_DIR / "data" / "state" / "lead_registry.db"
    OUTPUT_JSON_PATH: Path = BASE_DIR / "data" / "output" / "enriched_leads.json"

    # Execution Controls
    MAX_CONCURRENT_LEADS: int = int(os.getenv("MAX_CONCURRENT_LEADS", "2"))
    MIN_JUDGE_CONFIDENCE: int = int(os.getenv("MIN_JUDGE_CONFIDENCE", "70"))

    def validate(self) -> None:
        if not self.GOOGLE_API_KEY:
            raise ValueError("Missing GOOGLE_API_KEY in .env")
        if not self.TAVILY_API_KEY:
            raise ValueError("Missing TAVILY_API_KEY in .env")


settings = Settings()