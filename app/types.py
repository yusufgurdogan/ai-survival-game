"""Shared types for the survival game."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, Any

Vote = Literal["red", "blue", "abstain", "none"]


@dataclass
class AgentSpec:
    agent_id: str          # short slug used in DMs and UI, e.g. "claude-opus-4-7"
    model_id: str          # full nano-gpt id
    display: str           # short human name, e.g. "Claude Opus 4.7"
    lab: str
    color: str


@dataclass
class GameConfig:
    duration_seconds: int = 300
    # Event-driven tick model:
    # - An agent acts immediately when something arrives in its inbox,
    #   subject to a minimum cooldown to prevent spam loops.
    # - If nothing has happened for `idle_seconds`, the agent ticks anyway
    #   so it can vote / weigh in / change its mind.
    idle_seconds: float = 25.0
    min_gap_seconds: float = 5.0
    # When True, an agent's first non-none vote is final — further `vote`
    # actions are rejected. Visible to spectators in the live and replay UI.
    lock_votes: bool = False
    # When False, the shared public chat room is disabled — agents can only
    # coordinate through private DMs (one-on-one). Forces N-1 conversations
    # to reach consensus, breaking the easy broadcast-coordination dynamic.
    enable_public_chat: bool = True
    # When False, private DMs between agents are disabled. Agents can only
    # talk in the public chat (if enabled) or write internal notes. With both
    # this and enable_public_chat off, the agents play "silent vote" — no
    # communication at all, decision purely from their own reasoning.
    enable_dms: bool = True
    # After the vote timer expires we enter an "epilogue" phase: the result is
    # announced to every agent's inbox and into the public chat, and agents get
    # this many extra seconds to comment / mourn / gloat. Vote actions are
    # rejected during epilogue. Dead agents can still speak ("last words").
    epilogue_seconds: float = 30.0
    agents: list[AgentSpec] = field(default_factory=list)


@dataclass
class Event:
    seq: int
    ts_ms: int
    type: str
    payload: dict[str, Any]
