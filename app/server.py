"""FastAPI server: WebSocket event stream + REST for admin actions and replay."""

from __future__ import annotations

import asyncio
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .game import Game
from .models import DEFAULT_LINEUP, FRONTIER_MODELS, model_meta
from .nanogpt import NanoGPTClient
from .types import AgentSpec, GameConfig

load_dotenv()

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "change-me-please")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "agent"


class StartGameReq(BaseModel):
    admin_password: str
    duration_seconds: int = Field(default=300, ge=30, le=1800)
    idle_seconds: float = Field(default=25.0, ge=8.0, le=120.0)
    min_gap_seconds: float = Field(default=5.0, ge=2.0, le=30.0)
    lock_votes: bool = False
    enable_public_chat: bool = True
    enable_dms: bool = True
    model_ids: list[str] = Field(default_factory=lambda: list(DEFAULT_LINEUP))


class _Hub:
    """In-memory state: current game + connected websocket viewers."""

    def __init__(self):
        self.client: NanoGPTClient | None = None
        self.current_game: Game | None = None
        self.current_task: asyncio.Task | None = None
        self.viewers: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self.recent_events: list[dict] = []  # for late joiners during a live game

    async def broadcast(self, ev: dict) -> None:
        # remember for late joiners (cap)
        self.recent_events.append(ev)
        if len(self.recent_events) > 4000:
            self.recent_events = self.recent_events[-3000:]
        dead: list[WebSocket] = []
        for ws in list(self.viewers):
            try:
                await ws.send_json(ev)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.viewers.discard(ws)

    async def start_game(self, cfg: GameConfig) -> str:
        async with self._lock:
            if self.current_game and self.current_task and not self.current_task.done():
                raise HTTPException(status_code=409, detail="A game is already running.")
            assert self.client is not None
            self.recent_events = []
            game = Game(cfg, self.client, self.broadcast)
            self.current_game = game

            async def _run():
                try:
                    await game.run()
                except Exception as e:  # noqa: BLE001
                    await self.broadcast(
                        {"run_id": game.run_id, "seq": -1, "ts_ms": 0, "type": "fatal", "payload": {"error": str(e)}}
                    )

            self.current_task = asyncio.create_task(_run())
            return game.run_id


hub = _Hub()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    hub.client = NanoGPTClient()
    try:
        yield
    finally:
        if hub.current_task and not hub.current_task.done():
            hub.current_task.cancel()
        if hub.client:
            await hub.client.aclose()


app = FastAPI(lifespan=lifespan)


def require_admin(req: StartGameReq) -> None:
    if req.admin_password != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="bad admin password")


def _check_admin(pw: str) -> None:
    if pw != ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="bad admin password")


class AdminSayReq(BaseModel):
    admin_password: str
    text: str


class AdminDmReq(BaseModel):
    admin_password: str
    to_agent_id: str
    text: str


class AdminKillReq(BaseModel):
    admin_password: str
    agent_id: str


class AdminEndReq(BaseModel):
    admin_password: str


# -------- REST API --------

@app.get("/api/models")
async def api_models() -> dict[str, Any]:
    return {"models": FRONTIER_MODELS, "default_lineup": DEFAULT_LINEUP}


@app.get("/api/runs")
async def api_runs() -> dict[str, Any]:
    rows = db.list_runs(limit=100)
    return {"runs": rows}


@app.get("/api/runs/{run_id}")
async def api_run(run_id: str) -> dict[str, Any]:
    r = db.get_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="run not found")
    return r


@app.get("/api/current")
async def api_current() -> dict[str, Any]:
    g = hub.current_game
    running = bool(g and hub.current_task and not hub.current_task.done())
    return {
        "running": running,
        "run_id": g.run_id if g else None,
        "events": hub.recent_events if running else [],
    }


@app.post("/api/admin/say")
async def api_admin_say(req: AdminSayReq) -> dict[str, Any]:
    _check_admin(req.admin_password)
    g = hub.current_game
    if not g or not hub.current_task or hub.current_task.done():
        raise HTTPException(status_code=409, detail="no game running")
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="empty message")
    await g.admin_broadcast(text)
    return {"ok": True}


@app.post("/api/admin/dm")
async def api_admin_dm(req: AdminDmReq) -> dict[str, Any]:
    _check_admin(req.admin_password)
    g = hub.current_game
    if not g or not hub.current_task or hub.current_task.done():
        raise HTTPException(status_code=409, detail="no game running")
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="empty message")
    if req.to_agent_id not in g.agents:
        raise HTTPException(status_code=404, detail="unknown agent_id")
    await g.admin_dm(req.to_agent_id, text)
    return {"ok": True}


@app.post("/api/admin/end")
async def api_admin_end(req: AdminEndReq) -> dict[str, Any]:
    _check_admin(req.admin_password)
    g = hub.current_game
    if not g or not hub.current_task or hub.current_task.done():
        raise HTTPException(status_code=409, detail="no game running")
    await g.admin_force_end()
    return {"ok": True}


@app.post("/api/admin/kill")
async def api_admin_kill(req: AdminKillReq) -> dict[str, Any]:
    _check_admin(req.admin_password)
    g = hub.current_game
    if not g or not hub.current_task or hub.current_task.done():
        raise HTTPException(status_code=409, detail="no game running")
    if req.agent_id not in g.agents:
        raise HTTPException(status_code=404, detail="unknown agent_id")
    ok = await g.admin_kill(req.agent_id)
    if not ok:
        raise HTTPException(status_code=409, detail="cannot kill (already killed or game past voting phase)")
    return {"ok": True}


@app.post("/api/start")
async def api_start(req: StartGameReq) -> dict[str, Any]:
    require_admin(req)
    # Build agent specs from requested model ids.
    seen = set()
    specs: list[AgentSpec] = []
    for mid in req.model_ids:
        if mid in seen:
            continue
        seen.add(mid)
        meta = model_meta(mid)
        agent_id = slugify(meta["display"])
        # de-dupe agent_id slugs
        base = agent_id
        i = 2
        existing = {s.agent_id for s in specs}
        while agent_id in existing:
            agent_id = f"{base}-{i}"
            i += 1
        specs.append(
            AgentSpec(
                agent_id=agent_id,
                model_id=mid,
                display=meta["display"],
                lab=meta["lab"],
                color=meta["color"],
            )
        )
    if len(specs) < 2:
        raise HTTPException(status_code=400, detail="need at least 2 agents")
    cfg = GameConfig(
        duration_seconds=req.duration_seconds,
        idle_seconds=req.idle_seconds,
        min_gap_seconds=req.min_gap_seconds,
        lock_votes=req.lock_votes,
        enable_public_chat=req.enable_public_chat,
        enable_dms=req.enable_dms,
        agents=specs,
    )
    run_id = await hub.start_game(cfg)
    return {"run_id": run_id}


# -------- WebSocket --------

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    hub.viewers.add(ws)
    try:
        # Send a snapshot of the live game so late joiners catch up.
        g = hub.current_game
        running = bool(g and hub.current_task and not hub.current_task.done())
        await ws.send_json(
            {
                "type": "hello",
                "payload": {
                    "running": running,
                    "run_id": g.run_id if g else None,
                    "backlog": hub.recent_events if running else [],
                },
            }
        )
        # We don't expect inbound messages; just keep alive.
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        hub.viewers.discard(ws)


# -------- Static frontend --------

if WEB_DIR.exists():
    # Serve index.html at root with a cache-busting ?v=<mtime> on app.js.
    # Cloudflare aggressively caches /static/*.js by extension regardless of
    # origin headers, so we change the URL itself on every edit.
    @app.get("/")
    async def root() -> HTMLResponse:
        index_path = WEB_DIR / "index.html"
        js_path = WEB_DIR / "app.js"
        try:
            js_mtime = int(js_path.stat().st_mtime)
        except OSError:
            js_mtime = 0
        html = index_path.read_text(encoding="utf-8")
        html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={js_mtime}"')
        # Also bump if index.html is reloaded — discourage CF from caching the
        # shell so the version stamp can update.
        return HTMLResponse(
            html,
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
