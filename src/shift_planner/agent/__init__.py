"""Tool-calling agent with human-in-the-loop confirmation (FR-1-FR-5, D-26)."""

from __future__ import annotations

from shift_planner.agent.builder import build_agent
from shift_planner.agent.confirmation import InputChangeKind, InputConfirmation
from shift_planner.agent.context import AgentContext
from shift_planner.agent.llm import build_chat_model, build_model, scripted_model_path
from shift_planner.agent.pending import PendingChange, PendingChangeKind
from shift_planner.agent.proposals import ProposalResult, propose_week
from shift_planner.agent.scripted import ScriptedModel
from shift_planner.agent.settings import AgentConfigError, AgentSettings, load_agent_settings

__all__ = [
    "AgentConfigError",
    "AgentContext",
    "AgentSettings",
    "InputChangeKind",
    "InputConfirmation",
    "PendingChange",
    "PendingChangeKind",
    "ProposalResult",
    "ScriptedModel",
    "build_agent",
    "build_chat_model",
    "build_model",
    "load_agent_settings",
    "propose_week",
    "scripted_model_path",
]
