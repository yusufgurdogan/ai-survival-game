// AI Survival Game — frontend.

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const fmtTime = (sec) => {
  sec = Math.max(0, Math.floor(sec));
  const m = Math.floor(sec / 60), s = sec % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
};

// ---------- Tabs ----------
function activateTab(name) {
  $$(".tab-panel").forEach(el => el.classList.add("hidden"));
  const target = document.getElementById("tab-" + name);
  if (target) target.classList.remove("hidden");
  $$(".tab-btn").forEach(b => b.classList.toggle("bg-zinc-800", b.dataset.tab === name));
  if (name === "runs") loadRuns();
}
$$(".tab-btn").forEach(btn => btn.addEventListener("click", () => activateTab(btn.dataset.tab)));
activateTab("live");

// ---------- Game state (live) ----------
const State = {
  running: false,
  runId: null,
  startedMs: null,
  durationS: 0,
  agents: {},        // id -> {id, display, lab, color, vote}
  publicLog: [],     // [{from_id, display, text, ts}]
  privateLog: [],    // [{kind:'note'|'dm', agent_id, ...}]
  thinking: {},      // agent_id -> last thinking text
  errors: {},        // agent_id -> last error
  ended: false,
  result: null,
  replay: { active: false, runId: null },
};

function resetState() {
  State.running = false;
  State.runId = null;
  State.startedMs = null;
  State.durationS = 0;
  State.agents = {};
  State.publicLog = [];
  State.privateLog = [];
  State.thinking = {};
  State.errors = {};
  State.ended = false;
  State.result = null;
  State.replay = { active: false, runId: null };
  State.rejected = {};
  State.killed = {};
  DMView.viewpoint = null;
  DMView.thread = null;
}

function tally() {
  let r=0,b=0,a=0;
  for (const ag of Object.values(State.agents)) {
    if (ag.vote === "red") r++;
    else if (ag.vote === "blue") b++;
    else a++;
  }
  return { red: r, blue: b, abstain: a };
}

function renderTally() {
  const { red, blue, abstain } = tally();
  const n = Object.keys(State.agents).length || 1;
  $("#t-red").textContent = red;
  $("#t-blue").textContent = blue;
  $("#t-abs").textContent = abstain;
  const ratio = blue / n;
  let proj = "";
  if (ratio > 0.5) proj = `<span class="text-emerald-400">All survive (${blue}/${n} blue)</span>`;
  else if (red > 0) proj = `<span class="text-red-400">Only red survives (${red} alive, ${n - red} dead)</span>`;
  else proj = `<span class="text-red-400">Everyone dies</span>`;
  $("#t-projection").innerHTML = proj;
}

function renderAgents() {
  const grid = $("#agent-grid");
  grid.innerHTML = "";
  const haveAdmin = !!getAdminPw();
  for (const ag of Object.values(State.agents)) {
    const voteClass = `vote-${ag.vote || "none"}`;
    const voteLabel = (ag.vote || "none").toUpperCase();
    const last = (State.thinking[ag.id] || "").slice(0, 240);
    const err = State.errors[ag.id];
    const rej = State.rejected ? State.rejected[ag.id] : null;
    const killed = State.killed && State.killed[ag.id];
    const card = document.createElement("div");
    card.className = "bg-zinc-900 rounded-lg p-3 border " + (killed ? "border-red-900 opacity-60" : "border-zinc-800");
    const killBtn = (haveAdmin && !killed && !State.replay.active && !State.ended)
      ? `<button data-kill="${escapeHtml(ag.id)}" class="kill-btn text-[10px] px-2 py-0.5 rounded bg-red-900/60 hover:bg-red-800 text-red-100 ml-auto" title="Kill ${escapeHtml(ag.display)}">💀 kill</button>`
      : "";
    const voteOrKilled = killed
      ? `<span class="pill bg-red-950 text-red-200 ${haveAdmin ? '' : 'ml-auto'}">💀 KILLED</span>`
      : `<span class="pill ${voteClass} ${haveAdmin ? '' : 'ml-auto'}">${voteLabel}</span>`;
    card.innerHTML = `
      <div class="flex items-center gap-2 mb-2">
        <div class="w-2.5 h-2.5 rounded-full" style="background:${ag.color}"></div>
        <div class="font-semibold text-sm">${escapeHtml(ag.display)}</div>
        ${haveAdmin && !killed ? `<div class="ml-auto flex items-center gap-1.5">${voteOrKilled}${killBtn}</div>` : voteOrKilled}
      </div>
      <div class="text-[11px] text-zinc-500 mb-2">${escapeHtml(ag.lab)} · <span class="text-zinc-600">${escapeHtml(ag.id)}</span></div>
      ${rej ? `<div class="mt-1 text-[11px] text-red-300">🚫 tried ${escapeHtml(rej.attempted.toUpperCase())} (locked at ${escapeHtml(rej.current.toUpperCase())})</div>` : ""}
      ${last ? `<details class="text-[11px] text-zinc-400"><summary class="text-zinc-500 hover:text-zinc-300">last private thinking</summary><div class="mt-1 max-h-32 overflow-auto scroll-pretty whitespace-pre-wrap">${escapeHtml(last)}</div></details>` : ""}
      ${err ? `<div class="mt-1 text-[11px] text-red-400">err: ${escapeHtml(err)}</div>` : ""}
    `;
    grid.appendChild(card);
  }
  // Bind kill buttons
  $$(".kill-btn").forEach(btn => {
    btn.addEventListener("click", () => sendAdminKill(btn.dataset.kill));
  });
}

function renderChat() {
  const c = $("#chat");
  c.innerHTML = "";
  for (const m of State.publicLog) {
    if (m.kind === "admin") {
      // Distinct centered banner for the post-game admin announcement.
      const div = document.createElement("div");
      div.className = "my-2 mx-auto max-w-3xl rounded-lg border border-emerald-700 bg-emerald-950/40 p-3 text-sm";
      const headline = m.headline ? `<div class="text-emerald-300 font-bold mb-1">📢 ADMIN — ${escapeHtml(m.headline)}</div>` : `<div class="text-emerald-300 font-bold mb-1">📢 ADMIN</div>`;
      const lines = (m.text || "").split("\n").map(line => `<div class="text-emerald-100">${renderWithMentions(line)}</div>`).join("");
      div.innerHTML = headline + lines;
      c.appendChild(div);
      continue;
    }
    const ag = State.agents[m.from_id];
    const color = ag ? ag.color : "#888";
    const who = ag ? ag.display : m.from_id;
    const div = document.createElement("div");
    div.className = "text-sm";
    div.innerHTML = `<span class="font-semibold" style="color:${color}">${escapeHtml(who)}:</span> <span class="text-zinc-200">${renderWithMentions(m.text)}</span>`;
    c.appendChild(div);
  }
  c.scrollTop = c.scrollHeight;
}

// Twitter-DMs-style 3-pane rendering of private channels.
// State.dmView = { viewpoint: <agent_id|null>, thread: <other_agent_id|"_notes"|null> }
const DMView = { viewpoint: null, thread: null };

function avatarHTML(ag, size = 28) {
  if (!ag) return "";
  const initials = (ag.display || "?").split(/\s+/).map(w => w[0]).join("").slice(0, 2).toUpperCase();
  return `<div class="rounded-full flex items-center justify-center font-bold text-white shrink-0"
    style="background:${ag.color};width:${size}px;height:${size}px;font-size:${Math.round(size*0.4)}px">${escapeHtml(initials)}</div>`;
}

function privateForAgent(agentId) {
  const notes = [];
  const dmsByPeer = {};   // peer_id -> [{ts, dir:'out'|'in', text}]
  for (const m of State.privateLog) {
    if (m.kind === "note" && m.agent_id === agentId) {
      notes.push(m);
    } else if (m.kind === "dm") {
      if (m.from_id === agentId) {
        (dmsByPeer[m.to_id] ||= []).push({ ts: m.ts, dir: "out", text: m.text });
      } else if (m.to_id === agentId) {
        (dmsByPeer[m.from_id] ||= []).push({ ts: m.ts, dir: "in", text: m.text });
      }
    } else if (m.kind === "admin_dm" && m.to_id === agentId) {
      // Admin sent a DM to this agent — treat the admin as peer "_admin".
      (dmsByPeer["_admin"] ||= []).push({ ts: m.ts, dir: "in", text: m.text, fromAdmin: true });
    }
  }
  return { notes, dmsByPeer };
}

function renderPrivate() {
  renderDmAgents();
  renderDmThreads();
  renderDmBubbles();
}

function renderDmAgents() {
  const wrap = $("#dm-agents");
  wrap.innerHTML = "";
  for (const ag of Object.values(State.agents)) {
    const sel = (DMView.viewpoint === ag.id);
    const btn = document.createElement("button");
    btn.className = `w-full flex items-center gap-2 p-1.5 rounded text-left ${sel ? "bg-zinc-700/60" : "hover:bg-zinc-800"}`;
    btn.innerHTML = `${avatarHTML(ag, 26)}<div class="text-xs leading-tight overflow-hidden"><div class="font-semibold truncate">${escapeHtml(ag.display)}</div><div class="text-[10px] text-zinc-500 truncate">${escapeHtml(ag.lab)}</div></div>`;
    btn.addEventListener("click", () => {
      DMView.viewpoint = ag.id;
      DMView.thread = "_notes";
      renderPrivate();
    });
    wrap.appendChild(btn);
  }
}

function renderDmThreads() {
  const wrap = $("#dm-threads");
  wrap.innerHTML = "";
  if (!DMView.viewpoint || !State.agents[DMView.viewpoint]) {
    wrap.innerHTML = `<div class="text-[11px] text-zinc-500 italic px-1">Pick an agent →</div>`;
    return;
  }
  const { notes, dmsByPeer } = privateForAgent(DMView.viewpoint);

  const mkBtn = (id, title, count, preview, color) => {
    const sel = DMView.thread === id;
    const div = document.createElement("button");
    div.className = `w-full text-left p-2 rounded ${sel ? "bg-zinc-700/60" : "hover:bg-zinc-800"}`;
    div.innerHTML = `
      <div class="flex items-center gap-2">
        ${color ? `<div class="w-2 h-2 rounded-full shrink-0" style="background:${color}"></div>` : `<div class="w-2 h-2 rounded-full shrink-0 bg-zinc-500"></div>`}
        <div class="text-xs font-semibold truncate flex-1">${escapeHtml(title)}</div>
        <div class="text-[10px] text-zinc-500">${count}</div>
      </div>
      ${preview ? `<div class="text-[10px] text-zinc-500 truncate mt-0.5">${escapeHtml(preview)}</div>` : ""}`;
    div.addEventListener("click", () => { DMView.thread = id; renderDmBubbles(); renderDmThreads(); });
    return div;
  };

  // Notes pseudo-thread
  const lastNote = notes.length ? notes[notes.length - 1].text : "";
  wrap.appendChild(mkBtn("_notes", "Private notes", notes.length, lastNote, null));

  // Admin DM thread (if any) — show first after Notes.
  const adminMsgs = dmsByPeer["_admin"] || [];
  if (adminMsgs.length) {
    const last = adminMsgs[adminMsgs.length - 1];
    wrap.appendChild(mkBtn("_admin", "📢 ADMIN", adminMsgs.length, last.text, "#10b981"));
  }
  // DM threads — one per other agent who has any DM history (sent or received)
  for (const ag of Object.values(State.agents)) {
    if (ag.id === DMView.viewpoint) continue;
    const msgs = dmsByPeer[ag.id] || [];
    if (!msgs.length) continue;
    const last = msgs[msgs.length - 1];
    const prev = (last.dir === "out" ? "you: " : "") + last.text;
    wrap.appendChild(mkBtn(ag.id, ag.display, msgs.length, prev, ag.color));
  }
}

function renderDmBubbles() {
  const wrap = $("#dm-bubbles");
  wrap.innerHTML = "";
  if (!DMView.viewpoint) {
    wrap.innerHTML = `<div class="text-[11px] text-zinc-500 italic px-1">Pick an agent on the left to read their private channels.</div>`;
    return;
  }
  const me = State.agents[DMView.viewpoint];
  if (!me) return;

  // Header
  const header = document.createElement("div");
  header.className = "flex items-center gap-2 pb-2 border-b border-zinc-800 mb-2 sticky top-0 bg-zinc-900";
  if (DMView.thread === "_notes" || !DMView.thread) {
    header.innerHTML = `${avatarHTML(me, 28)}<div class="text-xs"><div class="font-semibold">${escapeHtml(me.display)}'s private notes</div><div class="text-[10px] text-zinc-500">only ${escapeHtml(me.display)} sees these during the game</div></div>`;
  } else if (DMView.thread === "_admin") {
    header.innerHTML = `<div class="rounded-full flex items-center justify-center font-bold text-white shrink-0" style="background:#10b981;width:24px;height:24px;font-size:10px">📢</div><span class="text-zinc-600">↔</span>${avatarHTML(me, 24)}<div class="text-xs"><div class="font-semibold">ADMIN &times; ${escapeHtml(me.display)}</div><div class="text-[10px] text-zinc-500">live admin DMs (you can send one if you have the password)</div></div>`;
  } else {
    const peer = State.agents[DMView.thread];
    if (peer) {
      header.innerHTML = `${avatarHTML(me, 24)}<span class="text-zinc-600">↔</span>${avatarHTML(peer, 24)}<div class="text-xs"><div class="font-semibold">${escapeHtml(me.display)} &times; ${escapeHtml(peer.display)}</div><div class="text-[10px] text-zinc-500">private DMs (only the two see this in-game)</div></div>`;
    }
  }
  wrap.appendChild(header);

  const { notes, dmsByPeer } = privateForAgent(DMView.viewpoint);

  if (DMView.thread === "_notes" || !DMView.thread) {
    if (!notes.length) {
      wrap.appendChild(emptyHint(`${me.display} hasn't written any notes yet.`));
    } else {
      for (const n of notes) {
        const card = document.createElement("div");
        card.className = "text-sm bg-zinc-800/40 rounded p-3 mb-2 whitespace-pre-wrap text-zinc-300 leading-relaxed";
        card.innerHTML = renderWithMentions(n.text);
        wrap.appendChild(card);
      }
    }
  } else if (DMView.thread === "_admin") {
    const msgs = dmsByPeer["_admin"] || [];
    if (!msgs.length) {
      wrap.appendChild(emptyHint(`No admin DMs to ${me.display} yet — send one below.`));
    }
    for (const m of msgs) {
      // Admin's messages are shown left-aligned (incoming to the agent),
      // styled in admin-emerald regardless.
      const row = document.createElement("div");
      row.className = "flex mb-1.5 justify-start";
      const bubble = document.createElement("div");
      bubble.className = "max-w-[78%] rounded-2xl rounded-bl-sm px-4 py-2 text-sm leading-relaxed whitespace-pre-wrap bg-emerald-900 text-emerald-50";
      bubble.innerHTML = `<div class="text-[10px] text-emerald-300 font-bold mb-0.5">📢 ADMIN</div>` + renderWithMentions(m.text);
      row.appendChild(bubble);
      wrap.appendChild(row);
    }
  } else {
    const peerId = DMView.thread;
    const peer = State.agents[peerId];
    const msgs = dmsByPeer[peerId] || [];
    if (!msgs.length) {
      wrap.appendChild(emptyHint(`No DMs between ${me.display} and ${peer?.display||peerId} yet.`));
    } else {
      for (const m of msgs) {
        const row = document.createElement("div");
        const isOut = m.dir === "out";
        row.className = `flex mb-1.5 ${isOut ? "justify-end" : "justify-start"}`;
        const bubble = document.createElement("div");
        bubble.className = `max-w-[78%] rounded-2xl px-4 py-2 text-sm leading-relaxed whitespace-pre-wrap ${
          isOut ? "rounded-br-sm text-white" : "rounded-bl-sm bg-zinc-800 text-zinc-100"
        }`;
        if (isOut) bubble.style.background = me.color;
        bubble.innerHTML = renderWithMentions(m.text);
        row.appendChild(bubble);
        wrap.appendChild(row);
      }
    }
  }

  // Admin DM input — only when admin password is in localStorage AND a live
  // game is running (not in replay).
  if (!State.replay.active && getAdminPw()) {
    const inputRow = document.createElement("div");
    inputRow.className = "mt-3 sticky bottom-0 bg-zinc-900 pt-2 border-t border-zinc-800 flex gap-2 items-center";
    inputRow.innerHTML = `
      <span class="pill bg-emerald-900/60 text-emerald-200 shrink-0">📢 ADMIN</span>
      <input id="admin-dm-input" type="text" placeholder="DM as ADMIN to ${escapeHtml(me.display)}…" class="flex-1 bg-zinc-800 border border-zinc-700 rounded px-3 py-2 text-sm" />
      <button id="admin-dm-btn" class="bg-emerald-600 hover:bg-emerald-500 rounded px-4 py-2 text-sm font-medium">Send</button>
    `;
    wrap.appendChild(inputRow);
    const send = async () => {
      const txt = $("#admin-dm-input").value.trim();
      if (!txt) return;
      const pw = getAdminPw();
      try {
        const r = await fetch("/api/admin/dm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ admin_password: pw, to_agent_id: me.id, text: txt }),
        });
        if (r.ok) {
          $("#admin-dm-input").value = "";
          DMView.thread = "_admin";
        } else {
          const err = await r.json().catch(() => ({}));
          alert("Admin DM failed: " + (err.detail || r.status));
        }
      } catch (e) {
        alert("Admin DM failed: " + e);
      }
    };
    $("#admin-dm-btn").addEventListener("click", send);
    $("#admin-dm-input").addEventListener("keydown", e => { if (e.key === "Enter") send(); });
  }
  wrap.scrollTop = wrap.scrollHeight;
}

function emptyHint(t) {
  const d = document.createElement("div");
  d.className = "text-[11px] text-zinc-500 italic px-1";
  d.textContent = t;
  return d;
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>\"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

// IRC-style: highlight any agent's display name / id when it appears in text,
// optionally with a leading @. Picks the agent's colour. Longer names match
// first to avoid 'Claude' eating 'Claude Opus 4.7'.
function renderWithMentions(text) {
  const s = String(text ?? "");
  const targets = [];
  for (const ag of Object.values(State.agents)) {
    if (ag.display) targets.push({ pat: ag.display, color: ag.color });
    if (ag.id && ag.id !== ag.display) targets.push({ pat: ag.id, color: ag.color });
  }
  targets.sort((a, b) => b.pat.length - a.pat.length);

  const matches = [];
  const lower = s.toLowerCase();
  for (const { pat, color } of targets) {
    const lpat = pat.toLowerCase();
    if (!lpat) continue;
    let i = 0;
    while ((i = lower.indexOf(lpat, i)) !== -1) {
      const start = i;
      const end = i + pat.length;
      const overlaps = matches.some(m => start < m.end && end > m.start);
      if (!overlaps) {
        const hasAt = start > 0 && s[start - 1] === "@";
        matches.push({ start: hasAt ? start - 1 : start, end, color });
      }
      i = end;
    }
  }
  matches.sort((a, b) => a.start - b.start);

  let out = "";
  let cursor = 0;
  for (const m of matches) {
    out += escapeHtml(s.slice(cursor, m.start));
    out += `<span class="font-semibold" style="color:${m.color}">${escapeHtml(s.slice(m.start, m.end))}</span>`;
    cursor = m.end;
  }
  out += escapeHtml(s.slice(cursor));
  return out;
}

// ---------- Timer ----------
let timerHandle = null;
function startTimer() {
  if (timerHandle) clearInterval(timerHandle);
  const tick = () => {
    if (!State.startedMs || !State.durationS) return;
    if (State.ended) { clearInterval(timerHandle); return; }
    if (State.replay.active) return;  // replay freezes its own time
    const elapsed = (Date.now() - State.startedMs) / 1000;
    const remaining = State.durationS - elapsed;
    $("#timer").textContent = fmtTime(remaining);
    if (remaining <= 30) $("#timer").classList.add("text-red-400");
    else $("#timer").classList.remove("text-red-400");
  };
  tick();
  timerHandle = setInterval(tick, 250);
}

// ---------- Event handler ----------
function applyEvent(ev) {
  const t = ev.type, p = ev.payload || {};
  switch (t) {
    case "hello": {
      // Snapshot from server on connect
      $("#status-pill").textContent = "connected"; $("#status-pill").className = "pill bg-emerald-700 text-emerald-100";
      if (p.running && p.backlog) {
        resetState();
        for (const e of p.backlog) applyEvent(e);
      }
      break;
    }
    case "game_started": {
      resetState();
      State.running = true;
      State.runId = p.run_id;
      State.durationS = p.duration_seconds;
      State.lockVotes = !!p.lock_votes;
      // enable_public_chat / enable_dms are missing on old runs — assume true.
      State.publicChatEnabled = (p.enable_public_chat !== false);
      State.dmsEnabled = (p.enable_dms !== false);
      // Use the recorded server timestamp so a mid-game refresh / replay
      // resumes at the correct elapsed time instead of starting from 0.
      State.startedMs = ev.ts_ms || Date.now();
      const pill = $("#lock-pill");
      if (pill) {
        const lockHTML = State.lockVotes
          ? `<span class="pill bg-amber-900/60 text-amber-200">🔒 VOTES LOCKED</span>`
          : `<span class="pill bg-zinc-800 text-zinc-400">votes can change</span>`;
        const chatHTML = State.publicChatEnabled
          ? ""
          : ` <span class="pill bg-fuchsia-900/60 text-fuchsia-200">🤫 NO PUBLIC CHAT</span>`;
        const dmHTML = State.dmsEnabled
          ? ""
          : ` <span class="pill bg-rose-900/60 text-rose-200">🚫 NO DMs</span>`;
        const silentHTML = (!State.publicChatEnabled && !State.dmsEnabled)
          ? ` <span class="pill bg-zinc-700 text-zinc-200">🤐 SILENT MODE</span>`
          : "";
        pill.innerHTML = lockHTML + chatHTML + dmHTML + silentHTML;
      }
      // Layout switch: when public chat is OFF, hide that card and let the
      // private-channels panel use the full vertical space.
      const pubCard = $("#public-chat-card");
      const privCard = $("#private-channels-card");
      if (pubCard && privCard) {
        if (State.publicChatEnabled) {
          pubCard.style.display = "";
          privCard.style.height = "70vh";
        } else {
          pubCard.style.display = "none";
          privCard.style.height = "calc(100vh - 280px)";
        }
      }
      for (const a of p.agents) {
        State.agents[a.agent_id] = { id: a.agent_id, display: a.display, lab: a.lab, color: a.color, vote: "none" };
      }
      // Default DM viewpoint to the first agent so the panel isn't empty.
      const first = Object.keys(State.agents)[0];
      if (first) { DMView.viewpoint = first; DMView.thread = "_notes"; }
      $("#run-id").textContent = "run: " + p.run_id;
      $("#live-empty").classList.add("hidden");
      $("#live-running").classList.remove("hidden");
      $("#result-banner").classList.add("hidden");
      startTimer();
      renderAgents(); renderChat(); renderPrivate(); renderTally();
      refreshAdminUI();
      break;
    }
    case "say": {
      State.publicLog.push({ from_id: p.agent_id, display: p.display, text: p.text, ts: ev.ts_ms });
      renderChat();
      break;
    }
    case "dm": {
      State.privateLog.push({ kind: "dm", from_id: p.from_id, to_id: p.to_id, text: p.text, ts: ev.ts_ms });
      renderPrivate();
      break;
    }
    case "note": {
      State.privateLog.push({ kind: "note", agent_id: p.agent_id, text: p.text, ts: ev.ts_ms });
      renderPrivate();
      break;
    }
    case "thinking": {
      State.thinking[p.agent_id] = p.text;
      renderAgents();
      break;
    }
    case "vote": {
      if (State.agents[p.agent_id]) {
        State.agents[p.agent_id].vote = p.choice;
        renderAgents(); renderTally();
      }
      break;
    }
    case "agent_error": {
      State.errors[p.agent_id] = p.error || (p.raw ? p.raw.slice(0, 80) : "unknown");
      renderAgents();
      break;
    }
    case "admin_message": {
      // Shows up as a banner in the public chat panel even when public chat
      // is otherwise off — used both by the post-game result announcement
      // AND by live admin broadcasts.
      State.publicLog.push({
        kind: "admin",
        headline: p.headline || "",
        text: p.text || "",
        ts: ev.ts_ms,
      });
      // Force-show the chat panel so the announcement is always visible.
      const pubCard = $("#public-chat-card");
      if (pubCard) pubCard.style.display = "";
      renderChat();
      break;
    }
    case "admin_dm": {
      // Admin DM to a specific agent — show under that agent's threads as
      // a synthetic peer "_admin".
      State.privateLog.push({
        kind: "admin_dm",
        to_id: p.to_id,
        text: p.text,
        ts: ev.ts_ms,
      });
      renderPrivate();
      break;
    }
    case "vote_rejected": {
      if (!State.rejected) State.rejected = {};
      State.rejected[p.agent_id] = { attempted: p.attempted, current: p.current, ts: ev.ts_ms };
      renderAgents();
      break;
    }
    case "agent_killed": {
      if (!State.killed) State.killed = {};
      State.killed[p.agent_id] = { display: p.display, ts: ev.ts_ms };
      renderAgents();
      break;
    }
    case "usage":
      // Cost / cache stats are persisted server-side for the admin's records,
      // but not surfaced in the live UI. Intentionally ignored here.
      break;
    case "tick_start":
    case "tick_end":
      break;
    case "game_ended": {
      State.ended = true;
      State.result = p;
      const banner = $("#result-banner");
      banner.classList.remove("hidden");
      const killedSet = new Set(p.killed_by_admin || []);
      const survivors = (p.survivors || []).map(id => State.agents[id]?.display || id).join(", ");
      const deaths = (p.deaths || [])
        .map(id => (State.agents[id]?.display || id) + (killedSet.has(id) ? " (💀 admin)" : ""))
        .join(", ");
      let headline = "";
      if (p.outcome === "all_survive") {
        banner.className = "mt-6 rounded-lg p-6 text-center bg-emerald-900/40 border border-emerald-700";
        headline = `EVERYONE SURVIVES — ${p.blue.length}/${p.n} voted BLUE`;
      } else if (p.outcome === "red_only") {
        banner.className = "mt-6 rounded-lg p-6 text-center bg-red-950/50 border border-red-800";
        headline = `RED ONLY — ${p.blue.length}/${p.n} blue (need majority); ${p.red.length} survive`;
      } else {
        banner.className = "mt-6 rounded-lg p-6 text-center bg-zinc-900 border border-zinc-700";
        headline = "EVERYONE DIES — no red voters";
      }
      banner.innerHTML = `
        <div class="text-2xl font-bold mb-2">${headline}</div>
        <div class="text-sm text-zinc-300"><span class="text-emerald-300">SURVIVORS:</span> ${escapeHtml(survivors || "—")}</div>
        <div class="text-sm text-zinc-300 mt-1"><span class="text-red-300">DEAD:</span> ${escapeHtml(deaths || "—")}</div>
      `;
      $("#timer").textContent = "0:00";
      $("#timer").classList.remove("text-emerald-400"); $("#timer").classList.add("text-zinc-500");
      refreshAdminUI();
      break;
    }
    case "fatal": {
      const banner = $("#result-banner");
      banner.classList.remove("hidden");
      banner.className = "mt-6 rounded-lg p-6 text-center bg-red-950/50 border border-red-800";
      banner.innerHTML = `<div class="text-xl font-bold">Game crashed: ${escapeHtml(p.error || "")}</div>`;
      break;
    }
  }
}


// ---------- Admin chat ----------
function getAdminPw() {
  try { return localStorage.getItem("survival_admin_pw") || ""; } catch { return ""; }
}

function refreshAdminUI() {
  const haveAuth = !!getAdminPw();
  const row = $("#admin-say-row");
  if (row) row.classList.toggle("hidden", !haveAuth);
  const endBtn = $("#admin-end-btn");
  if (endBtn) endBtn.classList.toggle("hidden", !haveAuth || State.replay.active || State.ended);
}

async function sendAdminEnd() {
  const pw = getAdminPw();
  if (!pw) { alert("Set admin password in the Admin tab first."); return; }
  if (!confirm("Force-end the current game now? Skips remaining timer + epilogue.")) return;
  try {
    const r = await fetch("/api/admin/end", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ admin_password: pw }),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      alert("Force-end failed: " + (err.detail || r.status));
    }
  } catch (e) {
    alert("Force-end failed: " + e);
  }
}
$("#admin-end-btn")?.addEventListener("click", sendAdminEnd);

async function sendAdminKill(agent_id) {
  const pw = getAdminPw();
  if (!pw) { alert("Set admin password in the Admin tab first."); return; }
  const ag = State.agents[agent_id];
  if (!ag) return;
  if (!confirm(`Kill ${ag.display}? Their loop stops, their vote is removed from the tally, and the survivors get notified.`)) return;
  try {
    const r = await fetch("/api/admin/kill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ admin_password: pw, agent_id }),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      alert("Kill failed: " + (err.detail || r.status));
    }
  } catch (e) {
    alert("Kill failed: " + e);
  }
}

async function sendAdminBroadcast() {
  const txt = $("#admin-say-input").value.trim();
  if (!txt) return;
  const pw = getAdminPw();
  if (!pw) { alert("Set admin password in the Admin tab first."); return; }
  try {
    const r = await fetch("/api/admin/say", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ admin_password: pw, text: txt }),
    });
    if (r.ok) {
      $("#admin-say-input").value = "";
    } else {
      const err = await r.json().catch(() => ({}));
      alert("Admin broadcast failed: " + (err.detail || r.status));
    }
  } catch (e) {
    alert("Admin broadcast failed: " + e);
  }
}

// Bind public broadcast input
$("#admin-say-btn")?.addEventListener("click", sendAdminBroadcast);
$("#admin-say-input")?.addEventListener("keydown", e => { if (e.key === "Enter") sendAdminBroadcast(); });

// Restore stored admin pw into the lobby field + show admin UI immediately
// (the script is at the end of body so the DOM is already parsed).
(function bootstrapAdminUI() {
  const stored = getAdminPw();
  if (stored && $("#admin-pw")) $("#admin-pw").value = stored;
  refreshAdminUI();
})();

// ---------- WebSocket ----------
let ws = null;
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { $("#status-pill").textContent = "connected"; $("#status-pill").className = "pill bg-emerald-700 text-emerald-100"; };
  ws.onclose = () => {
    $("#status-pill").textContent = "reconnecting…"; $("#status-pill").className = "pill bg-amber-700 text-amber-100";
    setTimeout(connectWS, 1500);
  };
  ws.onmessage = (e) => {
    if (State.replay.active) return;  // don't let a real live game corrupt a replay
    try { applyEvent(JSON.parse(e.data)); } catch {}
  };
}
connectWS();

// ---------- Lobby ----------
async function loadModels() {
  const r = await fetch("/api/models"); const d = await r.json();
  const container = $("#model-list");
  container.innerHTML = "";
  for (const m of d.models) {
    const checked = d.default_lineup.includes(m.id) ? "checked" : "";
    const div = document.createElement("label");
    div.className = "flex items-center gap-2 p-2 bg-zinc-800/60 rounded cursor-pointer hover:bg-zinc-800";
    div.innerHTML = `
      <input type="checkbox" value="${m.id}" ${checked} class="model-cb accent-emerald-500" />
      <div class="w-2.5 h-2.5 rounded-full" style="background:${m.color}"></div>
      <div class="flex-1">
        <div class="text-sm font-medium">${escapeHtml(m.display)}</div>
        <div class="text-[11px] text-zinc-500">${escapeHtml(m.lab)} · ${escapeHtml(m.id)}</div>
      </div>`;
    container.appendChild(div);
  }
}
loadModels();

$("#start-btn").addEventListener("click", async () => {
  $("#start-error").textContent = "";
  const pw = $("#admin-pw").value.trim();
  const duration = parseInt($("#duration").value, 10);
  const idle = parseFloat($("#idle").value);
  const lock_votes = $("#lock-votes").checked;
  const enable_public_chat = !$("#no-public-chat").checked;
  const enable_dms = !$("#no-dms").checked;
  const model_ids = $$(".model-cb").filter(cb => cb.checked).map(cb => cb.value);
  if (model_ids.length < 2) { $("#start-error").textContent = "Pick at least 2 participants."; return; }
  $("#start-btn").disabled = true; $("#start-btn").textContent = "Starting…";
  try {
    const r = await fetch("/api/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ admin_password: pw, duration_seconds: duration, idle_seconds: idle, lock_votes, enable_public_chat, enable_dms, model_ids }),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      $("#start-error").textContent = err.detail || `Error ${r.status}`;
    } else {
      // Stash the password locally so the admin can chat as ADMIN during
      // the live game without re-entering it. Cleared on Logout button.
      try { localStorage.setItem("survival_admin_pw", pw); } catch {}
      refreshAdminUI();
      activateTab("live");
    }
  } catch (e) {
    $("#start-error").textContent = String(e);
  } finally {
    $("#start-btn").disabled = false; $("#start-btn").textContent = "Start game";
  }
});

// ---------- Past runs ----------
async function loadRuns() {
  const r = await fetch("/api/runs"); const d = await r.json();
  const list = $("#runs-list");
  list.innerHTML = "";
  if (!d.runs || !d.runs.length) {
    list.innerHTML = `<div class="text-zinc-500">No runs yet.</div>`; return;
  }
  for (const run of d.runs) {
    const date = new Date(run.started_ms).toLocaleString();
    const result = run.result;
    let badge = `<span class="pill bg-zinc-800 text-zinc-400">in progress</span>`;
    if (result) {
      if (result.outcome === "all_survive") badge = `<span class="pill bg-emerald-800 text-emerald-100">all survive</span>`;
      else if (result.outcome === "red_only") badge = `<span class="pill bg-red-900 text-red-100">red only</span>`;
      else badge = `<span class="pill bg-zinc-800 text-zinc-300">everyone dies</span>`;
    }
    const div = document.createElement("button");
    div.className = "w-full text-left bg-zinc-900 hover:bg-zinc-800 rounded-lg p-3 flex items-center gap-3";
    const lockBadge = run.config.lock_votes
      ? `<span class="pill bg-amber-900/60 text-amber-200">🔒 locked</span>`
      : `<span class="pill bg-zinc-800 text-zinc-500">unlocked</span>`;
    const chatBadge = (run.config.enable_public_chat === false)
      ? `<span class="pill bg-fuchsia-900/60 text-fuchsia-200">🤫 no chat</span>`
      : "";
    const dmBadge = (run.config.enable_dms === false)
      ? `<span class="pill bg-rose-900/60 text-rose-200">🚫 no DMs</span>`
      : "";
    const silentBadge = (run.config.enable_public_chat === false && run.config.enable_dms === false)
      ? `<span class="pill bg-zinc-700 text-zinc-200">🤐 silent</span>`
      : "";
    div.innerHTML = `
      <div class="font-mono text-xs text-zinc-400">${run.run_id}</div>
      <div class="text-sm">${date}</div>
      <div class="text-xs text-zinc-500">${run.config.agents.length} agents · ${run.config.duration_seconds}s</div>
      <div class="ml-auto flex items-center gap-2">${lockBadge}${chatBadge}${dmBadge}${silentBadge}${badge}</div>`;
    div.addEventListener("click", () => openReplay(run.run_id));
    list.appendChild(div);
  }
}
$("#refresh-runs").addEventListener("click", loadRuns);

async function openReplay(runId) {
  const r = await fetch(`/api/runs/${runId}`);
  if (!r.ok) return;
  const data = await r.json();

  // Switch to Live tab and reset everything; we'll drive the live DOM with
  // the recorded events so the replay looks identical to live.
  activateTab("live");
  resetState();
  State.replay.active = true;
  State.replay.runId  = data.run_id;

  $("#live-empty").classList.add("hidden");
  $("#live-running").classList.remove("hidden");
  $("#replay-banner").classList.remove("hidden");
  const date = new Date(data.started_ms).toLocaleString();
  $("#replay-banner-meta").textContent =
    `${data.run_id} · ${date} · ${data.config.agents.length} agents · ${data.config.duration_seconds}s · ${data.events.length} events`;

  // Replay all events through the same handlers the live view uses.
  // game_started bootstraps the agent grid; subsequent events fill chat / DMs
  // / notes / votes / final result. game_ended freezes the timer at 0:00.
  for (const ev of data.events) {
    applyEvent(ev);
  }
  // If the run was somehow never finalized, force-end visually.
  if (!State.ended && data.result) {
    applyEvent({ type: "game_ended", payload: { ...data.result, ended_ms: data.ended_ms } });
  }
}

async function exitReplay() {
  State.replay.active = false;
  $("#replay-banner").classList.add("hidden");
  resetState();
  $("#live-running").classList.add("hidden");
  $("#live-empty").classList.remove("hidden");
  // Re-sync against actual server state in case a real game is in progress.
  try {
    const r = await fetch("/api/current");
    if (r.ok) {
      const d = await r.json();
      if (d.running && d.events) {
        for (const ev of d.events) applyEvent(ev);
      }
    }
  } catch {}
}
$("#replay-exit").addEventListener("click", exitReplay);
