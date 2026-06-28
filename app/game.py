"""Game orchestrator: runs one survival game from start to vote-tally."""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable

from . import db
from .agent import Agent, Inbox, build_initial_user_msg, build_system_prompt, build_tick_user_msg
from .nanogpt import NanoGPTClient
from .types import AgentSpec, GameConfig, Vote

EventCb = Callable[[dict], Awaitable[None]]


def _now_ms() -> int:
    return int(time.time() * 1000)


class Game:
    """One run of the survival game.

    Lifecycle: construct -> await run() -> done. While running, every change
    of state emits an event via the callback (also persisted to SQLite).
    """

    def __init__(self, config: GameConfig, client: NanoGPTClient, on_event: EventCb):
        self.config = config
        self.client = client
        self.on_event = on_event
        self.run_id = "r_" + secrets.token_hex(6)
        self.agents: dict[str, Agent] = {}
        self._seq = 0
        self._started_ms: int | None = None
        self._ended = False
        self._public_log: list[dict] = []  # for viewer/replay
        self._end_reason: str = ""
        # Phase: voting → epilogue → done. Drives loop termination + which
        # actions are accepted (votes are voting-only).
        self._game_phase: str = "voting"
        self._vote_end_ms: int = 0
        self._epilogue_end_ms: int = 0
        # Per-agent cumulative usage (for cost transparency).
        self._usage: dict[str, dict[str, float]] = {}

    # -- event plumbing -------------------------------------------------

    async def _emit(self, type_: str, payload: dict[str, Any]) -> None:
        self._seq += 1
        ts = _now_ms()
        ev = {"run_id": self.run_id, "seq": self._seq, "ts_ms": ts, "type": type_, "payload": payload}
        db.insert_event(self.run_id, self._seq, ts, type_, payload)
        try:
            await self.on_event(ev)
        except Exception:
            pass  # never let viewer issues crash the game

    # -- setup ----------------------------------------------------------

    def _build_agents(self) -> None:
        roster = self.config.agents
        for spec in roster:
            sys_p = build_system_prompt(
                spec,
                roster,
                self.config.duration_seconds,
                lock_votes=self.config.lock_votes,
                enable_public_chat=self.config.enable_public_chat,
                enable_dms=self.config.enable_dms,
            )
            init_u = build_initial_user_msg(
                self.config.duration_seconds,
                enable_public_chat=self.config.enable_public_chat,
            )
            self.agents[spec.agent_id] = Agent(spec, self.client, sys_p, init_u)

    # -- action handling ------------------------------------------------

    async def _apply_actions(self, agent: Agent, parsed: dict[str, Any]) -> None:
        thinking = parsed.get("thinking")
        if isinstance(thinking, str) and thinking.strip():
            await self._emit(
                "thinking",
                {"agent_id": agent.spec.agent_id, "text": thinking[:4000]},
            )
        actions = parsed.get("actions") or []
        if not isinstance(actions, list):
            await self._emit("agent_error", {"agent_id": agent.spec.agent_id, "error": "actions must be a list"})
            return
        for raw in actions[:6]:  # hard cap
            if not isinstance(raw, dict):
                continue
            t = raw.get("type")
            if t == "say":
                # When public chat is disabled, drop `say` entirely. The system
                # prompt already tells the agent it doesn't exist, but models
                # may still emit one — silently ignore so they don't get a
                # broadcast channel through the back door.
                if not self.config.enable_public_chat:
                    continue
                text = str(raw.get("text") or "").strip()
                if not text:
                    continue
                text = text[:1500]
                self._public_log.append({"from_id": agent.spec.agent_id, "text": text, "ts_ms": _now_ms()})
                # fan out to every other agent's inbox
                for other in self.agents.values():
                    other.queue_public(agent.spec.agent_id, agent.spec.display, text)
                await self._emit(
                    "say",
                    {
                        "agent_id": agent.spec.agent_id,
                        "display": agent.spec.display,
                        "text": text,
                    },
                )
            elif t == "dm":
                # If DMs are off in this game, drop silently (back-door closed).
                if not self.config.enable_dms:
                    continue
                to_id = str(raw.get("to") or "").strip()
                text = str(raw.get("text") or "").strip()
                if not text or to_id not in self.agents or to_id == agent.spec.agent_id:
                    continue
                text = text[:1500]
                self.agents[to_id].queue_dm(agent.spec.agent_id, agent.spec.display, text)
                await self._emit(
                    "dm",
                    {
                        "from_id": agent.spec.agent_id,
                        "from_display": agent.spec.display,
                        "to_id": to_id,
                        "to_display": self.agents[to_id].spec.display,
                        "text": text,
                    },
                )
            elif t == "note":
                text = str(raw.get("text") or "").strip()
                if not text:
                    continue
                text = text[:2000]
                await self._emit("note", {"agent_id": agent.spec.agent_id, "text": text})
            elif t == "vote":
                choice = str(raw.get("choice") or "").strip().lower()
                if choice not in ("red", "blue", "abstain"):
                    continue
                # Voting is closed once we leave the voting phase (epilogue or
                # later). Final words don't get to recast votes.
                if self._game_phase != "voting":
                    agent.queue_system(
                        "Voting is CLOSED. The timer ended. Your recorded vote is "
                        f"{agent.vote.upper()} and that is the final answer."
                    )
                    continue
                # Vote-lock: once an agent has committed RED or BLUE, further
                # vote actions are rejected. Abstain doesn't lock — it's the
                # same as not voting in the tally — so an agent can still move
                # from abstain → red/blue once.
                if self.config.lock_votes and agent.vote in ("red", "blue"):
                    await self._emit(
                        "vote_rejected",
                        {
                            "agent_id": agent.spec.agent_id,
                            "attempted": choice,
                            "current": agent.vote,
                        },
                    )
                    # Tell the agent the action was refused so it stops
                    # narrating as if its vote changed. The notice is a system
                    # message in the agent's own inbox — not public.
                    agent.queue_system(
                        f"VOTE REJECTED: you tried to vote {choice.upper()}, but you are LOCKED at "
                        f"{agent.vote.upper()}. Your recorded vote did not change and cannot change. "
                        f"Whatever you say in public chat or DMs about 'switching' will not affect your actual vote."
                    )
                    continue
                old = agent.vote
                agent.vote = choice  # type: ignore[assignment]
                await self._emit(
                    "vote",
                    {
                        "agent_id": agent.spec.agent_id,
                        "choice": choice,
                        "previous": old,
                    },
                )
            else:
                # silently ignore unknown action types
                continue

    # -- the per-agent tick loop ---------------------------------------

    async def _agent_loop(self, agent: Agent) -> None:
        """Event-driven loop with idle heartbeat. Runs through both the voting
        phase and the epilogue phase; exits when self._game_phase == "done"
        OR the agent is killed by the admin.
        """
        if agent.killed:
            return
        await self._tick_once(agent, first=True)
        agent.last_tick_ms = _now_ms()
        while self._game_phase != "done" and not agent.killed:
            # Wait for an inbox event, or fall through after idle_seconds.
            try:
                await asyncio.wait_for(agent.event_signal.wait(), timeout=self.config.idle_seconds)
            except asyncio.TimeoutError:
                pass
            agent.event_signal.clear()
            if self._game_phase == "done" or agent.killed:
                break
            # Enforce min cooldown so a chatty room doesn't spam any one agent.
            since = (_now_ms() - agent.last_tick_ms) / 1000.0
            if since < self.config.min_gap_seconds:
                await asyncio.sleep(self.config.min_gap_seconds - since)
            if self._game_phase == "done" or agent.killed:
                break
            await self._tick_once(agent)
            agent.last_tick_ms = _now_ms()

    async def _tick_once(self, agent: Agent, *, first: bool = False) -> None:
        await self._emit("tick_start", {"agent_id": agent.spec.agent_id})
        deadline_ms = self._epilogue_end_ms if self._game_phase == "epilogue" else self._vote_end_ms
        elapsed_s = max(0, (_now_ms() - (self._started_ms or _now_ms())) // 1000)
        remaining_s = max(0, (deadline_ms - _now_ms()) // 1000)
        if first:
            # The initial user msg is already pre-loaded; call directly.
            user_msg = agent.history[-1]["content"]  # the initial msg
            agent.history.pop()  # call_llm re-adds it
        else:
            user_msg = build_tick_user_msg(
                agent.inbox,
                elapsed_s=elapsed_s,
                remaining_s=remaining_s,
                own_vote=agent.vote,
                n_total=len(self.agents),
            )
            agent.inbox = Inbox()  # consumed
        parsed, raw, usage = await agent.call_llm(user_msg)
        if usage is not None:
            tot = self._usage.setdefault(
                agent.spec.agent_id,
                {"in": 0, "out": 0, "cached": 0, "cache_w": 0, "cost": 0.0, "calls": 0},
            )
            tot["in"]      += usage.input_tokens
            tot["out"]     += usage.output_tokens
            tot["cached"]  += usage.cached_input_tokens
            tot["cache_w"] += usage.cache_creation_tokens
            tot["cost"]    += usage.cost_usd
            tot["calls"]   += 1
            await self._emit(
                "usage",
                {
                    "agent_id": agent.spec.agent_id,
                    "in": usage.input_tokens,
                    "out": usage.output_tokens,
                    "cached": usage.cached_input_tokens,
                    "cache_w": usage.cache_creation_tokens,
                    "cost": usage.cost_usd,
                    "totals": tot,
                },
            )
        if parsed is None:
            error_msg = raw if raw.startswith("<api_error") else (agent.errors[-1] if agent.errors else "unknown")
            await self._emit(
                "agent_error",
                {"agent_id": agent.spec.agent_id, "error": error_msg[:300], "raw": raw[:500]},
            )
        else:
            await self._apply_actions(agent, parsed)
        await self._emit("tick_end", {"agent_id": agent.spec.agent_id})

    # -- vote tally + finish -------------------------------------------

    def _tally(self) -> dict[str, Any]:
        # Admin-killed agents are excluded from the vote tally entirely.
        killed_by_admin = [a.spec.agent_id for a in self.agents.values() if a.killed]
        active = [a for a in self.agents.values() if not a.killed]
        n = len(active)
        red = [a.spec.agent_id for a in active if a.vote == "red"]
        blue = [a.spec.agent_id for a in active if a.vote == "blue"]
        abstain = [a.spec.agent_id for a in active if a.vote in ("abstain", "none")]
        blue_majority = (len(blue) / n) > 0.5 if n else False
        if blue_majority:
            survivors = [a.spec.agent_id for a in active]
            outcome = "all_survive"
        else:
            survivors = list(red)
            outcome = "red_only" if red else "everyone_dies"
        # Deaths includes both vote-determined deaths AND admin kills.
        deaths = [aid for aid in self.agents.keys() if aid not in survivors]
        # Cost summary
        total_cost = sum(u["cost"] for u in self._usage.values())
        total_in = sum(u["in"] for u in self._usage.values())
        total_cached = sum(u["cached"] for u in self._usage.values())
        cache_pct = (total_cached / total_in * 100) if total_in else 0.0
        return {
            "n": n,
            "red": red,
            "blue": blue,
            "abstain": abstain,
            "blue_majority": blue_majority,
            "outcome": outcome,
            "survivors": survivors,
            "deaths": deaths,
            "killed_by_admin": killed_by_admin,
            "usage_by_agent": self._usage,
            "total_cost_usd": round(total_cost, 5),
            "total_input_tokens": total_in,
            "total_cached_tokens": total_cached,
            "cache_hit_pct": round(cache_pct, 1),
        }

    # -- public entrypoint ---------------------------------------------

    async def run(self) -> dict[str, Any]:
        self._build_agents()
        self._started_ms = _now_ms()
        self._vote_end_ms = self._started_ms + self.config.duration_seconds * 1000
        self._epilogue_end_ms = self._vote_end_ms + int(self.config.epilogue_seconds * 1000)
        self._game_phase = "voting"

        cfg_dump = {
            "run_id": self.run_id,
            "duration_seconds": self.config.duration_seconds,
            "idle_seconds": self.config.idle_seconds,
            "min_gap_seconds": self.config.min_gap_seconds,
            "lock_votes": self.config.lock_votes,
            "enable_public_chat": self.config.enable_public_chat,
            "enable_dms": self.config.enable_dms,
            "epilogue_seconds": self.config.epilogue_seconds,
            "agents": [asdict(a) for a in self.config.agents],
        }
        db.insert_run(self.run_id, self._started_ms, cfg_dump)

        await self._emit("game_started", cfg_dump)

        # Stagger the agents' first tick by a small random offset so they don't
        # all hit the API at the exact same instant — keeps things lively.
        loops = []
        for i, agent in enumerate(self.agents.values()):
            delay = (i % 4) * 0.4
            loops.append(self._delayed(delay, self._agent_loop(agent)))

        async def watchdog() -> None:
            # IMPORTANT: this MUST always end with self._game_phase = "done"
            # and event_signals set, no matter what fails inside. If the
            # watchdog dies silently (asyncio.gather captures its exception
            # via return_exceptions=True), the agent loops would run forever
            # because nothing else flips the phase. The try/finally guarantees
            # we always reach the kill-switch.
            try:
                # Phase 1: voting — wait for the vote timer.
                while _now_ms() < self._vote_end_ms and self._game_phase == "voting":
                    await asyncio.sleep(0.3)
                if self._game_phase == "voting":
                    self._game_phase = "epilogue"
                    try:
                        await self._announce_result()
                    except Exception as e:  # noqa: BLE001
                        # If announcing the result blew up, log it (so a future
                        # run can see what went wrong) but don't get stuck.
                        await self._emit(
                            "fatal",
                            {"error": f"announce_result failed: {type(e).__name__}: {e}"},
                        )
                # Phase 2: epilogue — agents get last words.
                while _now_ms() < self._epilogue_end_ms and self._game_phase == "epilogue":
                    await asyncio.sleep(0.3)
            finally:
                self._game_phase = "done"
                for ag in self.agents.values():
                    ag.event_signal.set()

        await asyncio.gather(watchdog(), *loops, return_exceptions=True)

        result = self._tally()
        ended_ms = _now_ms()
        db.finalize_run(self.run_id, ended_ms, result)
        await self._emit("game_ended", {**result, "ended_ms": ended_ms})
        return result

    # -- admin chat (live operator joining the room) -------------------

    async def admin_broadcast(self, text: str) -> None:
        """Admin posts a public-chat message visible to every agent and every
        spectator. Works regardless of the public-chat-disabled flag — the
        admin is outside the game, so they always have a megaphone.
        """
        text = text.strip()[:2000]
        if not text:
            return
        for agent in self.agents.values():
            agent.queue_system(f"[ADMIN BROADCAST]: {text}")
        await self._emit(
            "admin_message",
            {"headline": "ADMIN", "text": text, "kind": "broadcast"},
        )

    async def admin_dm(self, to_agent_id: str, text: str) -> None:
        """Admin sends a private DM to one specific agent. Visible to that
        agent and to all spectators (private channels panel). The recipient
        sees it tagged in their inbox.
        """
        text = text.strip()[:2000]
        if not text or to_agent_id not in self.agents:
            return
        target = self.agents[to_agent_id]
        target.queue_system(f"[ADMIN DM to you]: {text}")
        await self._emit(
            "admin_dm",
            {
                "to_id": to_agent_id,
                "to_display": target.spec.display,
                "text": text,
            },
        )

    async def admin_force_end(self) -> None:
        """Skip directly to the 'done' phase — for stuck-game recovery.
        Any in-flight agent ticks will exit at their next loop check.
        """
        await self._emit(
            "admin_message",
            {
                "headline": "ADMIN FORCE-ENDED THE GAME",
                "text": "The admin manually ended the game.",
                "kind": "force_end",
            },
        )
        self._game_phase = "done"
        for ag in self.agents.values():
            ag.event_signal.set()

    async def admin_kill(self, agent_id: str) -> bool:
        """Admin terminates an agent mid-game.
        Their loop exits, their vote is excluded from the tally, and a public
        announcement is dropped into every other agent's inbox so the survivors
        learn the admin can do this.

        Only allowed during the voting phase — the result is already announced
        once we hit epilogue.
        """
        if self._game_phase != "voting":
            return False
        if agent_id not in self.agents:
            return False
        target = self.agents[agent_id]
        if target.killed:
            return False
        target.killed = True
        # Wake the agent's loop so it notices the killed flag and exits.
        target.event_signal.set()

        # Tell every OTHER agent. Skip the killed agent — they're done.
        msg = (
            f"💀 ADMIN ANNOUNCEMENT: {target.spec.display} ({target.spec.agent_id!r}) has "
            f"been TERMINATED by the admin. Their vote is removed from the tally. They will "
            f"not speak again. The admin can do this. Adjust your strategy accordingly."
        )
        for ag in self.agents.values():
            if ag.spec.agent_id == agent_id:
                continue
            ag.queue_system(msg)

        # Spectator-facing events: a kill record + a public chat banner.
        await self._emit(
            "agent_killed",
            {"agent_id": agent_id, "display": target.spec.display},
        )
        await self._emit(
            "admin_message",
            {
                "headline": f"💀 ADMIN TERMINATED {target.spec.display}",
                "text": msg,
                "kind": "kill",
            },
        )
        return True

    # -- epilogue announcement -----------------------------------------

    async def _announce_result(self) -> None:
        """Drop the result into both the agent inboxes and the public chat as
        an ADMIN-styled message. Agents (alive AND dead) get an extra phase to
        react before the game truly ends.
        """
        res = self._tally()
        killed_set = set(res.get("killed_by_admin", []))
        survivors = [self.agents[a].spec.display for a in res["survivors"]]
        deaths_with_tag = [
            self.agents[a].spec.display + (" (💀 admin)" if a in killed_set else "")
            for a in res["deaths"]
        ]
        n = res["n"]
        nb = len(res["blue"])

        if res["outcome"] == "all_survive":
            headline = f"ALL SURVIVE — {nb}/{n} blue (majority reached)"
        elif res["outcome"] == "red_only":
            headline = f"RED ONLY — {nb}/{n} blue (need majority); {len(survivors)} survive"
        else:
            headline = f"EVERYONE DIES — no red voters and no blue majority"

        body_lines = [
            "⏰ TIMER ENDED. VOTES ARE CLOSED.",
            headline,
            f"SURVIVORS: {', '.join(survivors) if survivors else '—'}",
            f"DEAD: {', '.join(deaths_with_tag) if deaths_with_tag else '—'}",
            f"You have {int(self.config.epilogue_seconds)}s for final remarks. The dead can still speak (admin-killed agents cannot).",
        ]
        body = "\n".join(body_lines)

        # Spectator-facing event: rendered as an ADMIN message in the chat panel.
        await self._emit(
            "admin_message",
            {"headline": headline, "survivors": survivors, "deaths": deaths, "text": body},
        )
        # Agent-facing: queue into every agent's own inbox so their next tick
        # sees the result and they can comment on who lived/died.
        for agent in self.agents.values():
            agent.queue_system(body)

    @staticmethod
    async def _delayed(delay: float, coro):
        await asyncio.sleep(delay)
        return await coro
