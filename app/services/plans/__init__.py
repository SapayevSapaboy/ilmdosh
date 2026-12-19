from app.ai_settings import AISettings
from app.config import Settings
from app.db import Sessions
from app.services.ai import AIProvider
from app.services.plans.assistant import DatabaseCallLog, PlanAssistant
from app.services.plans.service import PlanService
from app.services.plans.sources import SourceFinder


def build_plans(
    settings: Settings, ai_settings: AISettings, sessions: Sessions, provider: AIProvider
) -> PlanService:
    key = settings.openalex_api_key
    finder = SourceFinder(key.get_secret_value() if key else None, settings.crossref_mailto)
    assistant = PlanAssistant(provider, DatabaseCallLog(sessions, ai_settings))
    return PlanService(sessions, assistant, finder)
