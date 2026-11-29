"""Fortune studio multi-agent package."""

from .config import HANDOFF_TOKEN_THRESHOLDS, Settings, load_settings
from .llm_agent import LLMAnswerer
from .model_router import (
    DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD,
    GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD,
    ModelRoute,
    route_task,
)

__all__ = [
    "Settings",
    "load_settings",
    "HANDOFF_TOKEN_THRESHOLDS",
    "GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD",
    "DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD",
    "ModelRoute",
    "route_task",
    "LLMAnswerer",
    "DestinyStudioAgentSystem",
]


def __getattr__(name: str):
    if name == "DestinyStudioAgentSystem":
        from .orchestrator import DestinyStudioAgentSystem

        return DestinyStudioAgentSystem
    raise AttributeError(name)
