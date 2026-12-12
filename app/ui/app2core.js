// generated from app/ui/app.html's inline script by app/web/scripts/build.mjs; do not edit

const $ = id => document.getElementById(id);
const Q = new URLSearchParams(location.search);
let CFG = {};   // from the Tauri shell's `config` command (main.rs); empty in a plain browser
// Served by the vizier server itself (GET /ui/app.html, the app's normal case since the loader): the server is this origin.
const FROM_SERVER = /^https?:$/.test(location.protocol) && location.pathname.startsWith("/ui/");
const DEFAULT = () => (CFG.server || "http://127.0.0.1:8786").replace(/\/+$/, "");
const store = { get(k) { try { return localStorage.getItem(k); } catch { return null; } },
                set(k, v) { try { localStorage.setItem(k, v); } catch {} } };
let SERVER = "";
// WebRTC media server (WHIP camera publish + WHEP call audio), e.g. MediaMTX; defaults to the Vizier server's origin.
const MEDIA = () => (Q.get("media") || CFG.media || SERVER).replace(/\/+$/, "");
const CAM_PATH = () => CFG.camPath || "cam", CALL_PATH = () => CFG.callPath || "call-out";
// Every server call goes through api(), which records the link's health (the deployment's issue 15077): on 2026-11-17 the
// display server was gone for 29 s mid-take and every tab replaced what it showed with "failed to fetch". Now a failed
// read keeps the last good one on screen with a dim "server unreachable · last read Ns ago · retrying" line (staleLine),
// every poller simply tries again on its next tick, and #dot says green (answered in the last 3 s), amber (in the last
// 15 s) or red, with the age in its tooltip.
// 2026-12-06 (lossy Wi-Fi, 430 ms / 40% loss): a call that gets no answer in 3 s is aborted (the queue pull gets 20 s: it is one big answer). THAT CALL ONLY: the abort never blanks the screen (the last good
// script and queue stay, a reconnecting line shows), and every poller backs off while calls fail (link.fails) instead of piling more on.
const link = { ok: 0, err: "", fails: 0 };
const api = (p, o, ms = 3000) => fetch(SERVER + "/" + p, { signal: AbortSignal.timeout(ms), ...o }).then(r => { link.ok = Date.now(); link.err = ""; link.fails = 0; return r; },
                                                       e => { link.err = e.name === "TimeoutError" || e.name === "AbortError" ? "no answer" : (e.message || String(e)); link.fails++; throw e; });
const netErr = e => !!e && (e.name === "TimeoutError" || e.name === "AbortError" || e.name === "TypeError");
function staleLine(P) {
  if (!P.stale) return "";
  const s = link.ok ? Math.round((Date.now() - link.ok) / 1000) + " s ago" : "not yet";
  return `<div class="msg" style="color:var(--dim)">reconnecting · last read ${s} · retrying</div>`;
}
// A panel read that fails keeps the panel's last good data (marked stale); only a panel that never read shows the error.
async function readPanel(name, path, failed) {
  const P = panel[name];
  try { P.data = await getJSON(path); P.stale = ""; }
  catch (e) { if (netErr(e) || (P.data && !P.data.error && P.data.reachable !== false)) P.stale = e.message || "no answer"; else P.data = failed(e.message); }
}
setInterval(() => {
  const age = Date.now() - link.ok, d = $("dot");
  d.classList.toggle("on", age < 3000); d.classList.toggle("amber", age >= 3000 && age < 15000);
  d.title = "link to the vizier service: " + (link.ok ? "last answer " + Math.round(age / 1000) + " s ago" : "no answer yet") + (link.err ? " · " + link.err : "");
}, 500);
// every(ms, fn): fn again ms after the last run FINISHED, never while it is still waiting on the server. setInterval
// stacked requests whenever the server answered slower than the interval, and those piled-up polls held the page's
// connections the keys' own POSTs then queued behind.
const every = (ms, fn) => { const tick = async () => { try { await fn(); } catch {} setTimeout(tick, ms * Math.min(6, 1 + Math.floor(link.fails / 3))); }; setTimeout(tick, ms); };   // backs off up to 6x while calls fail
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");

// ---------- mode: derived from /health every second, never stored ----------
let health = { recording: null, call: null }, pinned = null, mode = null;
const liveCall = () => !!health.call && !/^(bench-|probe)/.test(health.call);
function autoMode() { return "tscript"; }   // VSLs by default; Calls only when he picks it or a call starts
let frontSent = null;
function refreshTabs() {
  if (mode && mode !== frontSent) { frontSent = mode; api("state/front", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tab: mode, build: CFG.build || null }) }).catch(() => {}); }
  $("tab-calls").classList.toggle("on", mode === "calls");
  for (const k of PANELS) $("tab-" + k).classList.toggle("on", mode === k);
  $("tab-cal").classList.toggle("on", mode === "cal");
  $("tab-rec").classList.toggle("on", mode === "rec" && rtab === "script");
  $("tab-ctx").classList.toggle("on", mode === "rec" && rtab === "context");
  // update bottom mode bar pills
  document.querySelectorAll("#modebar .mode-pill").forEach(p => {
    p.classList.toggle("on", p.dataset.mode === mode);
  });
  document.querySelectorAll("#modeoverlay .mode-option").forEach(o => {
    o.classList.toggle("on", o.dataset.target === mode);
  });
}
const PANELS = ["settings", "tscript"];   // the deployment's issue 13798: Scout's panels beside CALLS (QC, APPROVAL removed 2026-11-22)
const MODES = ["rec", "calls", ...PANELS, "qc", "approval", "cal"];   // qc/approval: stub sections, never reached by Tab
function goTab(n) {   // VSLs / Calls / SETTINGS: the one row at the top
  pinned = (n === "calls" || n === "cal" || PANELS.includes(n)) ? n : "tscript"; setMode();
  if (PANELS.includes(n)) panelOpen(n);
  if (n === "cal") calOpen();
  refreshTabs();
}
function setMode() {
  const m = pinned || autoMode();
  if (m !== mode) {
    mode = m;
    for (const k of MODES) { $("m-" + k).classList.toggle("on", m === k); $("tab-" + k).classList.toggle("on", m === k); }
    document.title = "Eagle Live"; document.body.dataset.mode = m;
    render();
  }
  for (const k of MODES) $("tab-" + k).classList.toggle("pinned", pinned === k);
  refreshTabs();
  if (!liveCall() && pcs.length) leave();   // the call ended: stop sending the camera
}
$("tab-cal").onclick = () => goTab("cal"); $("tab-calls").onclick = () => goTab("calls"); for (const k of PANELS) $("tab-" + k).onclick = () => goTab(k); $("tab-rec").onclick = () => goTab("script"); $("tab-ctx").onclick = () => goTab("context");
async function pollHealth() {
  try {
    const h = await api("health").then(r => r.json());
    health = h; recording = !!h.recording;
    if (LOCAL && !(h.caps && h.caps.includes("queue-since"))) { LOCAL = false; LQ.ready = false; if (qw) { qw.terminate(); qw = null; } }   // an older server (UI deployed first): the file-reading path, never a blank screen
    if (h.recording) {   // no recording mark here: OBS's red border is the signal (issue 14552, "less is more")
      const part = String(h.recording).split("-")[0], i = takes.findIndex(k => letterOf(k) === part);
      if (i >= 0 && i !== t) goTake(i);
    }
    else if (!$("rec").textContent.startsWith("saved")) $("rec").textContent = "";
    autoCam(!!h.cam_wanted);
    if (h.vsl) vslFromServer(h.vsl);
    setMode();
    uiWatch(h);
  } catch {}   // #dot is painted from link (api) every 500 ms
}

// ---------- the page follows main: /health "ui" (the server's app/ui commit + hash) ----------
// This page is served by the vizier server (GET /ui/app.html, read from disk; gitops keeps the checkout at main), so a merged
// UI change is a reload, never an app rebuild. It reloads itself when the hash moves, never while a take records. The
// bundled copy (the app's fallback when the server did not answer at launch) goes back to the loader once the server serves /ui.
let uiHash = null;
function takeBusy(h) {
  const v = h.vsl || {}, st = h.studio || {};
  return !!(h.recording || v.on || v.actual || v.pending || v.busy || (st.recording && st.age_s != null && st.age_s < 60));
}
// <loader-retry>
// The bundled fallback also goes back to the loader as soon as the LOADER's UI origin answers /health with a ui, whatever this
// page's SERVER is (UTO-14092, Tyler 12-11: "it consistently says not able to connect to ra server"). uiWatch only runs on a
// good read of SERVER, so a bundled page whose SERVER was not that origin (no https "server" in the config: the default
// http://127.0.0.1:8786, or a tailnet IP) never read one, never went back, and said "unreachable" until Eagle Live restarted.
// The origin is index.html's own: ?ui= · config "ui" · an https "server" (config, then the saved setting) · Ra :8448.
function loaderOrigin(q, cfg, saved) {
  const https = [cfg.server, saved].find(s => /^https:/.test(s || ""));
  return (q.get("ui") || cfg.ui || https || "https://ra.tail4016d7.ts.net:8448").replace(/\/+$/, "");
}
async function loaderRetry() {
  if (FROM_SERVER || !window.__TAURI__ || CFG.ui === "bundled" || takeBusy(health)) return;
  try {
    const h = await fetch(loaderOrigin(Q, CFG, store.get("vizier.server")) + "/health", { cache: "no-store", signal: AbortSignal.timeout(4000) }).then(r => r.json());
    if (h.ok && h.ui) location.replace("index.html" + location.search);
  } catch {}   // Ra (or this laptop's tailnet) is still down: the next tick tries again
}
// </loader-retry>
function uiWatch(h) {
  const v = h.ui && h.ui.hash;
  if (!v || takeBusy(h)) return;
  if (!FROM_SERVER) {   // the bundled fallback: try the served page again, at most once a minute
    if (!window.__TAURI__ || CFG.ui === "bundled") return;
    let last = 0; try { last = +sessionStorage.getItem("vizier.uiTry") || 0; sessionStorage.setItem("vizier.uiTry", Date.now()); } catch {}
    if (Date.now() - last > 60000) location.replace("index.html" + location.search);
    return;
  }
  if (uiHash === null) uiHash = v;
  else if (v !== uiHash) { tl("ui changed on the server: " + uiHash + " -> " + v + " (" + (h.ui.commit || "").slice(0, 12) + "), reloading"); location.reload(); }
}

// ---------- CALLS: the live call copilot, silent text only ----------
// GET /calls/state every 1 s while the tab shows. callsRender is pure (tested in calls.test.mjs): the transcript lines
// (ME / THEM, interim dim), the cards newest on top (an empty ASKED or NEXT is left out: a POST /bullets card is SAY only),
// the title and the listening flag (a line or card in the last 15 s).
// <calls-render>
const CALLS_MODES = { copilot: "Copilot", listen: "Listen only", practice: "Practice", brief: "Brief" };
function callsMd(md) {   // a small, safe markdown: # ## ### headings, - lists, **bold**, paragraphs; all text escaped first
  const e = x => String(x == null ? "" : x).replace(/&/g, "&amp;").replace(/</g, "&lt;"), inl = x => e(x).replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  let out = "", ul = false;
  for (const raw of String(md || "").split("\n")) {
    const l = raw.trimEnd(), li = l.match(/^\s*[-*]\s+(.*)$/), h = l.match(/^(#{1,3})\s+(.*)$/);
    if (li) { if (!ul) { out += "<ul>"; ul = true; } out += "<li>" + inl(li[1]) + "</li>"; continue; }
    if (ul) { out += "</ul>"; ul = false; }
    if (h) out += `<h${h[1].length}>${inl(h[2])}</h${h[1].length}>`; else if (l.trim()) out += "<p>" + inl(l) + "</p>";
  }
  return out + (ul ? "</ul>" : "");
}
function callsPostHtml(pc) {
  if (!pc) return "";
  const e = x => String(x == null ? "" : x).replace(/&/g, "&amp;").replace(/</g, "&lt;"), fu = pc.followup || {}, st = fu.status || "none";
  // "done" only for a call that really happened (server `completed`; an old panel without it: it had lines). Tyler 12-11 (ask 9490): a Terac
  // interview that was opened and ended with no conversation read "done".
  const fin = pc.completed != null ? !!pc.completed : Number(pc.lines) > 0;
  return `<div class="pc"><h1>${e(pc.title || "Call")} · ${fin ? "done" : "not done"}</h1>${fin ? "" : `<p>Ended before the conversation: ${Number(pc.lines) ? Number(pc.lines) + " lines, not both sides" : "nothing was said"}. Still to do.</p>`}${fin && Number(pc.lines) ? `<p>${Number(pc.lines)} lines</p>` : ""}`
    + `<b class="k">Summary</b>${pc.summary ? "<p>" + e(pc.summary) + "</p>" : "<p>No summary yet.</p>"}`
    + `<b class="k">What they asked</b>${(pc.asks || []).length ? "<ul>" + pc.asks.map(a => "<li>" + e(a) + "</li>").join("") + "</ul>" : "<p>Nothing recorded.</p>"}`
    + `<b class="k">Follow-up</b><p><span class="fu">${e(st)}</span></p>${fu.draft ? `<pre class="draft">${e(fu.draft)}</pre>` : ""}`
    + (pc.build ? `<b class="k">Build</b><p>${e(pc.build)}</p>` : "") + `</div>`;
}
function callsRender(st, now, clearedAt) {
  const e = x => String(x == null ? "" : x).replace(/&/g, "&amp;").replace(/</g, "&lt;"), cut = clearedAt || 0;
  const mode = st && CALLS_MODES[st.mode] ? st.mode : "copilot", quiet = mode === "listen";   // listen-only: a card is never drawn, whatever arrives
  const lines = ((st && st.transcript) || []).filter(l => l.t > cut), cards = quiet ? [] : ((st && st.cards) || []).filter(c => c.t > cut);
  const hm = t => { const d = new Date(t * 1000); return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); };
  const last = Math.max(0, ...lines.map(l => l.t), ...cards.map(c => c.t));
  const open = cards.filter(c => !c.used).reverse(), usedN = cards.length - open.length;   // newest first; the first is the current card
  return {
    title: (st && st.title) || "no call", mode, modeLabel: CALLS_MODES[mode],
    listening: last > 0 && now / 1000 - last < 15,
    lines: lines.map(l => `<p class="ln ${l.speaker === "ME" ? "me" : "them"}${l.final ? "" : " partial"}" data-id="${l.id}"><i>${l.speaker === "ME" ? "ME" : "THEM"}</i>${e(l.text)}</p>`).join(""),
    cards: open.map((c, i) => `<section class="card ${i ? "old" : "cur"}" data-id="${c.id}"><time>${hm(c.t)}</time><button class="used" data-id="${c.id}" title="done with this one: clear it">Used</button>${c.asked ? `<div class="asked"><b>ASKED</b>${e(c.asked)}</div>` : ""}<div class="say"><b>SAY</b>${e(c.say)}</div>${c.next ? `<div class="next"><b>NEXT</b>${e(c.next)}</div>` : ""}${c.source ? `<div class="src"><b>SOURCE</b>${e(c.source)}</div>` : ""}</section>`).join("")
      + (usedN ? `<div class="usedn">${usedN} used</div>` : ""),
    dead: !!(st && st.active && mode !== "brief" && st.capture && !st.capture.alive),
    deadMsg: st && st.capture ? "NOT LISTENING" + (st.capture.hb_age != null ? " · no audio for " + Math.round(st.capture.hb_age) + " s" : st.capture.line_age != null ? " · no transcript for " + Math.round(st.capture.line_age) + " s" : " · no transcript yet") : "",
    openCards: open.length, newestId: cards.reduce((m, c) => Math.max(m, c.id), 0),
    hasBrief: !!(st && String(st.brief || "").trim()), brief: callsMd(st && st.brief),
    hasPost: !!(st && st.postcall), post: callsPostHtml(st && st.postcall), postAt: (st && st.postcall && st.postcall.ended_at) || 0,
  };
}
// </calls-render>
// <calls-autotab>
// `calls start` brings the Calls tab up by itself (2026-11-23): the reader must not have to press Tab before a
// call. A START is an active state that is new: it was inactive, or its title changed, or the tab was just cleared (calls
// start resets then starts within milliseconds, and calls stop leaves active=true, so a 2 s poll can miss the false in
// between). Only a start switches, so the reader can still leave Calls during a call and it will not snap back.
function callsAutoTab(prev, st) {
  const active = !!(st && st.active), title = (st && st.title) || "";
  const n = ((st && st.transcript) || []).length + ((st && st.cards) || []).length;
  const p = prev || { active: false, title: "", n: 0 };
  const show = active && (!p.active || title !== p.title || (p.n > 0 && n === 0));
  return { active, title, n, show };
}
// A NEW card (an id above every one already seen) brings Calls up whatever tab is open (12-06: bullets landed on Calls while the
// speaker script showed, and were never seen). The first poll only records the id; listen-only has no cards, so never switches.
function callsNewCard(prevMax, st) {
  const cards = (st && st.mode !== "listen" && st.cards) || [], max = cards.reduce((m, c) => Math.max(m, c.id), 0);
  return { max: prevMax == null ? max : Math.max(prevMax, max), show: prevMax != null && cards.some(c => c.id > prevMax && !c.used) };
}
// Which panel the Calls tab shows by itself: a mode change to brief shows the brief, a new post-call shows it, a new call shows the live view.
function callsAutoView(prev, st) {
  const mode = (st && st.mode) || "copilot", at = (st && st.postcall && st.postcall.ended_at) || 0, title = (st && st.title) || "";
  const p = prev || { mode: "copilot", postAt: 0, title: "", active: false }, active = !!(st && st.active);   // the first poll counts as a change from a blank page
  let view = null;
  if (mode !== p.mode) view = mode === "brief" ? "brief" : "live";
  if (active && (!p.active || title !== p.title)) view = mode === "brief" ? "brief" : "live";
  if (at && at !== p.postAt) view = "post";   // last, so a call that just ended shows its After-call panel
  return { state: { mode, postAt: at, title, active }, view };
}
// </calls-autotab>
let callsPrev = null, callsMax = null, callsViewPrev = null, callsView = "live";
async function watchCallsStart() {
  let st; try { st = await getJSON("calls/state"); } catch { return; }
  const r = callsAutoTab(callsPrev, st);
  callsPrev = r;
  if (r.show && mode !== "calls") goTab("calls");
}
let callsCut = Number(store.get("calls.cut")) || 0, callsKey = "";
function setCallsView(v) {
  callsView = v;
  $("callsbody").style.display = v === "live" ? "" : "none"; $("callsbrief").hidden = v !== "brief"; $("callspost").hidden = v !== "post";
  for (const k of ["live", "brief", "post"]) $("vw-" + k).classList.toggle("on", k === v);
}
async function pollCalls() {
  let st; try { st = await getJSON("calls/state"); } catch { return; }
  const nc = callsNewCard(callsMax, st); callsMax = nc.max;
  if (nc.show && mode !== "calls") goTab("calls");   // a new card shows whatever tab is open
  if (mode !== "calls") return;
  const r = callsRender(st, Date.now(), callsCut);
  const av = callsAutoView(callsViewPrev, st); callsViewPrev = av.state;
  if (av.view) setCallsView(av.view);
  $("callstitle").textContent = r.title; $("callslive").classList.toggle("on", r.listening);
  const mb = $("callsmode"); mb.textContent = r.modeLabel; mb.className = r.mode;
  $("callsdead").hidden = !r.dead; $("callsdead").textContent = r.deadMsg;
  $("vw-brief").hidden = !r.hasBrief; $("vw-post").hidden = !r.hasPost;
  if ((callsView === "brief" && !r.hasBrief) || (callsView === "post" && !r.hasPost)) setCallsView("live");
  const key = r.lines + "\n" + r.cards + "\n" + r.brief + "\n" + r.post;
  if (key === callsKey) return;
  callsKey = key;
  const tr = $("callstr"), stick = tr.scrollHeight - tr.scrollTop - tr.clientHeight < 80;
  tr.innerHTML = '<div class="sp"></div>' + (r.lines || '<div class="none">Waiting for the call.</div>');
  $("callscards").innerHTML = r.cards || (r.mode === "listen" ? '<div class="none">Listen only: transcript and notes, no prompts.</div>' : '<div class="none">Cards appear here, newest on top.</div>');
  $("callsbrief").innerHTML = r.brief; $("callspost").innerHTML = r.post;
  if (stick) tr.scrollTop = tr.scrollHeight;
}
const callsPost = (path, b) => api("calls/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
$("callscards").onclick = async ev => {   // Used: clear that card
  const b = ev.target.closest && ev.target.closest("button.used"); if (!b) return;
  try { await callsPost("used", { id: Number(b.dataset.id) }); } catch {}
  callsKey = ""; pollCalls();
};
$("callsmode").onclick = async () => {   // the badge cycles the mode
  const order = Object.keys(CALLS_MODES), cur = $("callsmode").className.split(" ")[0];
  try { await callsPost("mode", { mode: order[(order.indexOf(cur) + 1) % order.length] }); } catch {}
  callsKey = ""; pollCalls();
};
for (const k of ["live", "brief", "post"]) $("vw-" + k).onclick = () => setCallsView(k);
// Clear empties the Calls tab on the server (POST /calls/clear: transcript and cards gone, the call stays open). /calls/reset
// needs the X-Vizier-Write secret the app never holds, so Clear used to be refused and the cards came back. Only if the server
// cannot be reached does the screen fall back to hiding what arrived before now (the local cut).
$("callsclear").onclick = async () => {
  let ok = false;
  try { ok = (await api("calls/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).ok; } catch {}
  callsCut = ok ? 0 : Date.now() / 1000; store.set("calls.cut", String(callsCut)); callsKey = ""; pollCalls();
};

// ---------- RECORD: the prompter ----------
// No key instructions on screen; a take can also be started from outside (POST /prompter/record) and the app follows
// the part being recorded. Keys and the clicker drive the scroll:
//   Space P B . F5 Enter   play/pause the scroll, nothing else (a clicker's "black screen"/"start show" send B . F5).
//                    No key, click or scroll ever STARTS a recording take on its own (a stray take ran 04:20-04:36Z
//                    2026-11-12 from a Space press): a take starts only on R (or POST /prompter/record from outside).
//   R                start a take of the shown part      Esc  stop the scroll and the recording
//   Mouse wheel / trackpad   scroll the script by hand at any time; it pauses the auto-scroll (manual always wins)
//   PageDown/Up, Arrow Down/Up   next/previous line (the clicker's forward/back), works while scrolling
//   + = ]  /  - _ [  faster / slower      Ctrl + / Ctrl -  bigger / smaller type (SCRIPT and CONTEXT together)
//   Home  top of the part
//   Arrow Right/Left next/previous part (restarts the take file while recording)      Esc  stop the recording
// The scroll is continuous (requestAnimationFrame, px/s, and the loop only runs while playing: an always-on 60 Hz loop
// kept the WebView busy for nothing and made the cursor drag over the window, #12581); the current line is the one crossing the reading line, a
// third of the way down. A key acts synchronously and the next frame shows it; window.vizierKeyLatency measures it
// (keydown timestamp -> the frame after the one that drew the change).
let SCRIPT_NAME = "Script";   // the script's own "# " title, from /prompter/context
let takes = [], t = 0, recording = false, playing = false, built = "", curIdx = -1;
let speed = +store.get("vizier.speed") || 60;   // px per second
const TYPE_MAX = 28;   // issue 14087: a readable prompter is 28 px or less (the user, 3:13 AM MT 11/16: "the text is extremely large")
let fontPx = Math.min(TYPE_MAX, +store.get("vizier.type2") || 22);   // SCRIPT and CONTEXT share it (CSS --type)
// On SCRIPT the DOM holds only the spoken lines: the coach note, the BUILD log, the part title and the last CONTEXT render are
// emptied, not just hidden, so a CDP read of the window finds no outline label (issue 14087). CONTEXT refills them.
const onScript = () => mode === "rec" && rtab === "script";
function clearForScript() { $("coach").innerHTML = ""; $("coach").style.display = "none"; $("build").innerHTML = ""; $("build").classList.remove("on"); $("doc").innerHTML = ""; }
const READ_AT = 0.10;                            // the reading line, as a fraction of the prompter's height
// Only spoken lines reach the SCRIPT tab (the user 2026-11-16 3:13 AM, recording a VSL from an outline: "I'm barely able to
// read the script... there's this section called coach on part... build", vizier#15). Dropped: headings (#), coaching notes (a >
// quote or a Coach: / Coach on part N: / Note: / Direction: / Cue: / Tone: / Delivery: / Beat: / Pause: label), rules (---),
// whole-line stage directions in [] or (), and the [show] / [scout] on-screen cues; a list marker is stripped. The server's
// parse_takes (server/vizier.py) drops the same, so an agent's line numbers (/prompter/goto, /prompter/position) match the
// screen and the arrows never step onto a hidden paragraph; the rule lives here too so an older server still renders clean.
// "(scout) line" stays: scout speaks it.
const NOT_SPOKEN = /^(#|>|(-{3,}|\*{3,}|_{3,})$|\[[^\]]*\]$|\([^)]*\)$|\[(show|scout)\]|(coach(ing)?(\s+on\s+part\s+\S+)?|notes?|directions?|cues?|tone|delivery|beat|pause)\s*[:\-–—])/i;
const spoken = lines => lines.map(l => String(l).trim().replace(/^([-*•]|\d+[.)])\s+/, "").trim()).filter(l => l && !NOT_SPOKEN.test(l));
// Author labels never reach the screen: with "hideLabels": ["editor"] in the app's config, "(editor, 2026-11-12)" in a
// title and "editor:" before a line are dropped (for scripts several writers annotate). Empty list = shown as written.
const labels = () => (CFG.hideLabels || []).map(x => String(x).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).filter(Boolean);
const unlabel = s => {
  const l = labels(); if (!l.length) return String(s).trim();
  const A = "(?:" + l.join("|") + ")";
  return String(s).replace(new RegExp("\\s*\\(" + A + "(?:,[^)]*)?\\)", "gi"), "").replace(new RegExp("^\\s*" + A + ":\\s*", "i"), "").trim();
};
const letterOf = k => (k.title.match(/^([A-Za-z0-9]+)/) || ["X"])[0];
const paras = () => $("text").querySelectorAll("p");
function hud() {
  $("spd").textContent = (playing ? "▶ " : "❚❚ ") + Math.round(speed) + " px/s · " + fontPx + " px";
  $("spd").classList.toggle("play", playing);
}
function render() {
  if (mode === "calls" || mode === "cal" || PANELS.includes(mode)) { $("title").textContent = ""; return; }
  const k = takes[t];
  if (!k) { $("title").textContent = takes.length ? "" : "no takes yet"; return; }
  const name = unlabel(k.title.replace(/^[A-Za-z0-9]+\s*·\s*/, ""));
  $("title").textContent = mode === "rec" ? "" : `${SCRIPT_NAME} · part ${t + 1} of ${takes.length} · ${name}`;
  const lines = spoken(k.lines), key = t + "\n" + JSON.stringify(lines);
  if (key !== built) {   // a new part, or a live edit of this one: rebuild, keeping the reader's line when the part is the same
    const samePart = built.split("\n")[0] === String(t), keep = samePart ? Math.max(0, curIdx) : 0;
    built = key;
    // each written word is a span
    const words = l => sayText(l).split(/\s+/).filter(Boolean).map(w => `<span class="w">${esc(w)}</span>`).join(" ");
    $("text").innerHTML = `<div class="padtop"></div>` + lines.map(l => `<p>${/^\s*\(scout\)/i.test(l) ? `<span class="mark">(Eagle)</span> ` : ""}${words(l)}</p>`).join("") + `<div class="pad"></div>`;
    curIdx = -1; goLine(Math.min(keep, lines.length - 1));
    // Built while hidden (the takes can arrive before the first /health sets the mode, or SCRIPT is behind CONTEXT): mark()
    // saw no geometry and marked the LAST line. Build again on the next render, once it shows (the smoke test caught it).
    if (!$("text").clientHeight) built = "";
  }
  hud();
}
function lineTop(i) { const p = paras()[i]; return p ? p.offsetTop - $("text").clientHeight * READ_AT : 0; }
function goLine(i) {
  const n = paras().length; if (!n) return;
  i = Math.max(0, Math.min(n - 1, i)); $("text").scrollTop = lineTop(i); mark();
}
function mark() {   // the current line = the last paragraph whose top is at or above the reading line
  const ps = paras(), y = $("text").scrollTop + $("text").clientHeight * READ_AT + 2;
  let i = 0; while (i + 1 < ps.length && ps[i + 1].offsetTop <= y) i++;
  if (i !== curIdx) { if (ps[curIdx]) ps[curIdx].classList.remove("cur"); if (ps[i]) ps[i].classList.add("cur"); curIdx = i; reportPos(); }
}
let lastPos = "", gotoSeq = -1;
// The reader's own keys (arrows, Home, the wheel, a clicker) are the ONLY thing that moves the prompter (the reader 2026-11-22: "I will speak
// and I will press Down"). Nothing here listens: no speech-follow, no auto-advance, no cue follower.
const sayText = l => unlabel(String(l).replace(/^\s*\(scout\)\s*/i, ""));
let gotoAt = 0;
function applyGoto(g) {   // POST /prompter/goto: the take flow's reset to part 1 line 1 when it loads a script (never driven by speech)
  if (mode === "tscript") {   // the Speaker Script: the reset lands on the line at once
    const n = tsLines(panel.tscript.data), want = Math.max(0, (g.line || 1) - 1); tsSetCur(n ? Math.min(n - 1, want) : want);
    tsPinSoon();
    reportTs(); return;
  }
  if (g.part >= 1 && g.part - 1 !== t) goTake(g.part - 1);
  if (g.line >= 1) goLine(g.line - 1);
}
const gotoWS = () => !!(health.caps && health.caps.includes("goto-ws"));   // a server that pushes goto on /feed: no polling at all
every(1500, async () => {   // only against a server without the goto frame (older deploy)
  if (gotoWS() || !(mode === "tscript" || (mode === "rec" && takes.length))) return;
  const g = await api("prompter/goto").then(r => r.json()).catch(() => null);
  if (!g) return;
  if (gotoSeq < 0) { gotoSeq = g.seq; return; }   // the first read only learns the counter
  if (g.seq === gotoSeq) return;
  gotoSeq = g.seq; applyGoto(g);
});
function reportPos() {   // where the reader is in the script, for whoever drives the screen (POST /prompter/position)
  const k = takes[t]; if (!k) return;
  const lines = spoken(k.lines);
  const body = JSON.stringify({ part: t + 1, parts: takes.length, title: k.title, line: curIdx + 1, lines: lines.length, text: (lines[curIdx] || "") });
  if (body === lastPos) return; lastPos = body;
  api("prompter/position", { method: "POST", headers: { "Content-Type": "application/json" }, body }).catch(() => {});
}
function step(d) { if (takes[t]) { goLine(curIdx + d); } }
window.vizierStep = d => {
  if (mode === "cal") { $("p-cal").scrollTop += d * 120; return; }
  if (PANELS.includes(mode)) return panelStep(d);   // global Up / Down drive the panel's list
  if (mode !== "rec") return;
  if (rtab === "script") step(d); else $("doc").scrollTop += d * 140;   // CONTEXT / DO NOT SAY scroll by hand
};
window.vizierPart = d => { if (PANELS.includes(mode)) return panelChange(d); if (mode === "rec" && takes.length) { goTake(t + d); if (recording) record(); } };   // global Left / Right (main.rs)
window.vizierTop = () => {   // the TOP button (Alt+T is gone, issue 17206): line 0 of the CURRENT script, lit, panel scrolled to the top (Tab / S switch tabs)
  if (mode === "tscript") { tsCur = 0; drawTscript(); $("p-tscript").scrollTop = 0; reportTs(); }
};
window.vizierTab = () => {   // Tab in the page: VSLs -> Calls -> SETTINGS -> VSLs (the order of the row at the top)
  // (the deployment's issue 13798; the user 2026-11-15 3:13 PM, "I can't tab over to script": the script is in the cycle).
  const order = ["calls", ...PANELS], cur = mode;
  goTab(cur === "context" ? "calls" : order[(order.indexOf(cur) + 1) % order.length]);
};   // the app's global Alt+Down / Alt+Up (main.rs)
function goTake(i) { t = takes.length ? (i + takes.length) % takes.length : 0; built = ""; curIdx = 0; lastPos = ""; render(); }
let last = 0, looping = false, pos = 0;   // pos: fractional scroll (scrollTop rounds to device pixels)
function frame(ts) {
  if (!playing) { looping = false; last = 0; return; }   // paused: no frames at all until play() restarts the loop
  if (mode === "rec" && rtab === "script") {
    const el = $("text"), dt = last ? Math.min(0.1, (ts - last) / 1000) : 0;
    if (Math.abs(pos - el.scrollTop) > 2) pos = el.scrollTop;   // moved by a key or the wheel: continue from there
    pos += speed * dt; el.scrollTop = pos;
    mark();
    if (el.scrollTop >= lineTop(paras().length - 1) - 1) { playing = false; hud(); }   // last line reached: hold
  }
  last = ts; requestAnimationFrame(frame);
}
function play(on) {
  playing = on === undefined ? !playing : on; hud();
  if (playing && !looping) { looping = true; last = 0; pos = $("text").scrollTop; requestAnimationFrame(frame); }
}
function setSpeed(f) { speed = Math.max(10, Math.min(400, speed * f)); store.set("vizier.speed", speed); hud(); }
function setFont(d) {
  const keep = curIdx; fontPx = Math.max(12, Math.min(TYPE_MAX, fontPx + d)); store.set("vizier.type2", fontPx);
  document.documentElement.style.setProperty("--type", fontPx + "px"); goLine(keep); hud();
}
// Every take records on the server from the camera stream: space starts a new file for the shown take (and the
// scroll), switching take starts the next file, Esc stops. Same POSTs as prompter.html.
async function record(stop) {
  const r = await api("prompter/record", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(stop ? { stop: true } : { take: letterOf(takes[t]) }) }).then(r => r.json()).catch(() => ({}));
  recording = !stop && !!r.recording; if (recording) showTab("script"); render();
  $("rec").textContent = !recording && r.stopped ? "saved " + r.stopped.split("/").pop() : "";
  pollHealth();
}
const lat = [];
window.vizierKeyLatency = () => {
  const s = lat.slice().sort((a, b) => a - b), q = f => s.length ? +s[Math.min(s.length - 1, Math.floor(f * s.length))].toFixed(1) : null;
  return { n: s.length, p50: q(.5), p95: q(.95), max: s.length ? +s[s.length - 1].toFixed(1) : null };
};
document.addEventListener("keydown", e => {   // CALLS and the panels: Tab, arrows, Enter, S (the app focused)
  if (e.target.tagName === "INPUT") return;
  const k = e.key;
  if (mode === "rec" && k !== "Tab") return;   // SCRIPT / CONTEXT keys: the prompter's own handler below
  if (k === "Tab" && !e.ctrlKey && !e.altKey) window.vizierTab();
  else if ((k === "s" || k === "S") && !e.ctrlKey && !e.altKey) goTab("script");
  else if (mode === "cal" && (k === "ArrowDown" || k === "ArrowUp")) $("p-cal").scrollTop += (k === "ArrowDown" ? 1 : -1) * 120;
  else if (mode === "cal" && k === "Enter") { const n = (calData && calData.events || []).find(e => e.join_url); if (n) calJoin(n.id); }
  else if (!PANELS.includes(mode)) return;
  else if (k === "ArrowDown") panelStep(1);
  else if (k === "ArrowUp") panelStep(-1);
  else if (k === "ArrowRight") panelChange(1);
  else if (k === "ArrowLeft") panelChange(-1);
  else if (k === "Enter" || k === " ") panelChange(1, true);
  else return;
  e.preventDefault();
});
const PAUSE_KEYS = new Set(["p", "P", "b", "B", ".", "F5", "Enter", "Pause", "MediaPlayPause"]);
document.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT" || mode !== "rec" || !takes.length) return;
  if (rtab !== "script" && e.key !== " " && e.key !== "Escape") return;   // CONTEXT / DO NOT SAY: arrows scroll the page
  const k = e.key;
  if (e.ctrlKey && (k === "+" || k === "=")) setFont(4);
  else if (e.ctrlKey && (k === "-" || k === "_")) setFont(-4);
  else if (k === "ArrowRight") { goTake(t + 1); if (recording) record(); }
  else if (k === "ArrowLeft") { goTake(t - 1); if (recording) record(); }
  else if (k === "Escape") { play(false); record(true); }
  else if (k === "ArrowDown" || k === "PageDown") step(1);
  else if (k === "ArrowUp" || k === "PageUp") step(-1);
  else if (k === "Home") { goLine(0); }
  else if (k === " " || PAUSE_KEYS.has(k)) play();
  else if (k === "+" || k === "=" || k === "]") setSpeed(1.15);
  else if (k === "-" || k === "_" || k === "[") setSpeed(1 / 1.15);
  else return;
  e.preventDefault();
  const t0 = e.timeStamp; requestAnimationFrame(() => requestAnimationFrame(() => { lat.push(performance.now() - t0); if (lat.length > 500) lat.shift(); }));
});
// Wheel / trackpad: the reader's hand wins. It pauses the auto-scroll and moves the text (line-mode deltas from a wheel are
// in lines, so they are scaled to pixels).
$("text").addEventListener("wheel", e => {
  e.preventDefault(); if (playing) play(false);
  $("text").scrollTop += e.deltaMode === 1 ? e.deltaY * fontPx * 1.4 : e.deltaY; mark();
}, { passive: false });
$("text").onclick = () => step(1);
document.documentElement.style.setProperty("--type", fontPx + "px");
async function coach() {
  const n = await api("prompter/note").then(r => r.json()).catch(() => null);
  if (!n) return;
  if (onScript()) { $("coach").innerHTML = ""; $("coach").style.display = "none"; return; }
  $("coach").innerHTML = n.text ? `<b>Coach on part ${esc(String(n.take).split("-")[0])}:</b> ` + esc(n.text) : "";
  $("coach").style.display = n.text ? "" : "none";
}
async function scripts() {
  const j = await api("prompter/scripts").then(r => r.json()).catch(() => null);
  if (j && JSON.stringify(j) !== JSON.stringify(takes)) { takes = j; if (t >= takes.length) { t = 0; built = ""; } render(); }
}

// ---------- RECORD tabs: CONTEXT (<script>-context.md) and DO NOT SAY (the script's un-numbered blocks) ----------
let rtab = "script", ctx = { context: "", notes: [] }, ctxKey = "";
function inline(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>"); }
function md(src) {   // just enough markdown for these notes: # headings, nested - / 1. lists, paragraphs, **bold**, `code`
  let out = "", stack = [], para = [];
  const flush = () => { if (para.length) { out += `<p>${inline(para.join(" "))}</p>`; para = []; } };
  const close = (to) => { while (stack.length > to) out += `</li></${stack.pop().tag}>`; };
  for (const raw of src.split("\n")) {
    const h = raw.match(/^(#{1,3})\s+(.*)/), li = raw.match(/^(\s*)([-*]|\d+\.)\s+(.*)/);
    if (h) { flush(); close(0); out += `<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`; }
    else if (li) {
      flush();
      const depth = Math.floor(li[1].length / 2) + 1, tag = /\d/.test(li[2]) ? "ol" : "ul";
      if (depth > stack.length) { while (stack.length < depth) { out += `<${tag}><li>`; stack.push({ tag }); } }
      else { close(depth); out += `</li><li>`; }
      out += inline(li[3]);
    } else if (!raw.trim()) { flush(); close(0); }
    else if (stack.length && /^\s+/.test(raw)) out += " " + inline(raw.trim());   // a wrapped list item
    else { close(0); para.push(raw.trim()); }
  }
  flush(); close(0); return out;
}
function showTab(tb) {
  if (recording || tb === "notes") tb = "script";
  rtab = tb;
  document.querySelectorAll("#rtabs span").forEach(s => s.classList.toggle("on", s.dataset.t === tb));
  $("prompt").style.display = tb === "script" ? "" : "none";
  $("doc").classList.toggle("on", tb !== "script");
  if (tb === "script") render();   // a part built while the prompter was hidden is built again now that it shows
  if (tb === "script" && mode === "rec") clearForScript();   // CONTEXT refills them on the next poll (coach 2 s, build 5 s)
  if (tb === "context") {
    const top = $("doc").scrollTop;
    const doing = buildLines.slice().reverse().map(l => { const m = l.match(/^(?:\d{4}-\d\d-\d\d[ T])?(\d\d:\d\dZ?):?\s+(.*)$/);
      return `<div class="l">${m ? `<span class="t">${esc(m[1])}</span>${esc(m[2])}` : esc(l)}</div>`; }).join("");
    $("doc").innerHTML = `<h2>WHAT EAGLE IS DOING</h2><div id="doing">${doing || "<p>Nothing running right now.</p>"}</div>` + md(ctx.context.split("\n").map(l => /^#/.test(l) ? unlabel(l) : l).join("\n"));
    $("doc").scrollTop = top;
  }
  refreshTabs();
}
document.querySelectorAll("#rtabs span").forEach(s => s.onclick = () => { showTab(s.dataset.t); $("doc").scrollTop = 0; });
async function context() {
  const j = await api("prompter/context").then(r => r.json()).catch(() => null);
  if (!j) return;
  const key = JSON.stringify(j);
  if (key === ctxKey) return;
  ctxKey = key; ctx = j;
  SCRIPT_NAME = unlabel((j.title || "Script").replace(/:.*$/, ""));
  const notesTab = document.querySelector('#rtabs [data-t="notes"]');
  notesTab.textContent = j.notes.some(n => /^do not say/i.test(n.title)) ? "DO NOT SAY" : "NOTES";
  notesTab.hidden = !j.notes.length;
  document.querySelector('#rtabs [data-t="context"]').hidden = !j.context;
  $("rtabs").classList.toggle("on", !!(j.context || j.notes.length));
  if ((rtab === "context" && !j.context) || (rtab === "notes" && !j.notes.length)) rtab = "script";
  const top = $("doc").scrollTop; showTab(rtab); $("doc").scrollTop = top;   // a live edit keeps the reader's place
  render();
}

// ---------- SETTINGS / DESKS / AGENTS: Scout's panels (the deployment's issue 13798, "Scout == Vizier") ----------
// Every setting of the agent behind this window is here and changes by keyboard alone: Up/Down pick a row, Left/Right
// change it (the app's global arrows reach the panel even when another window has focus; Alt+K releases them).
// SETTINGS reads GET /settings. DESKS: Right or Enter asks the server to
// open the picked desk (POST /desks/open). AGENTS: GET /agents, each lane agent's liveness.
const panel = { settings: { sel: 0, data: null, err: "", stale: "" }, desks: { sel: 0, data: null, err: "", stale: "" }, agents: { sel: 0, data: null, err: "", stale: "" }, tscript: { sel: 0, data: null, err: "", stale: "" }, qc: { sel: 0, data: null, err: "", stale: "" }, approval: { sel: 0, data: null, err: "", stale: "" } };
// An endpoint this server does not have (404: /player/banner, /calls/state on 2026-12-06) is asked again in 60 s, not every second.
const GONE_OK = new Set(["player/banner", "calls/state"]), gone = {};
async function getJSON(path) {
  if (gone[path] > Date.now()) throw new Error("404 (not on this server)");
  const r = await api(path);
  if (r.status === 404 && GONE_OK.has(path)) { gone[path] = Date.now() + 60000; throw new Error("404"); }
  return r.json();
}
async function postJSON(path, b) {
  const r = await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
  const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || ("HTTP " + r.status)); return j;
}
function settingRows() {
  const d = panel.settings.data || {};
  return [
    { k: "call", label: "A call is live", v: d.call_live == null ? "unknown" : (d.call_live ? "yes" : "no"), h: "", ro: true },
  ];
}
function drawSettings() {
  const P = panel.settings, d = P.data, el = $("p-settings"), rows = settingRows();
  P.sel = Math.max(0, Math.min(rows.length - 1, P.sel));
  let head = "";
  if (!d) head = `<div class="msg">reading the settings…</div>`;
  el.innerHTML = staleLine(P) + head + (P.err ? `<div class="msg err">${esc(P.err)}</div>` : "") + rows.map((r, i) =>
    `<div class="row${i === P.sel ? " sel" : ""}${r.ro ? " ro" : ""}" data-i="${i}"><span class="k">${r.label}</span><span class="v">${r.v}</span><span class="h">${r.h}</span></div>`).join("");
  el.querySelectorAll(".row").forEach(x => x.onclick = () => { P.sel = +x.dataset.i; panelChange(1, true); selIntoView("p-settings"); });
}
async function loadSettings() { await readPanel("settings", "settings", m => ({ reachable: false, error: m })); if (mode === "settings") drawSettings(); }
function changeSetting() { drawSettings(); }   // every row is read-only now

// ---------- VSL take: the agent's "record" (POST /vsl on the server) drives one switch. The page shows the asked-for state
// in the same frame (optimistic) and /health (every 1 s) brings the server's truth, so the page and server never disagree.
const vslS = { on: false, busy: null, error: "", configured: true, local: 0 };
function vslLabel() {
  if (!vslS.configured) return '<span>not configured on this server</span>';
  const s = vslS.busy === "saving" ? ' <span style="color:var(--dim)">· saving the last take…</span>' : vslS.busy === "starting" ? ' <span style="color:var(--dim)">· starting…</span>' : "";
  return (vslS.on ? '<span class="on rec">Recording</span>' : '<span class="off">Not recording</span>') + s + (vslS.error ? ` <span style="color:var(--rec)">· ${esc(vslS.error)}</span>` : "");
}
function vslPaint() {   // issue 14552: no REC pill; the SETTINGS row is the only place the state is written
  if (mode === "settings") drawSettings();
}
function vslFromServer(v) {
  if (Date.now() - vslS.local < 1500 && v.on !== vslS.on) return;   // our own press is still on its way to the server
  Object.assign(vslS, { on: !!v.on, busy: v.busy || null, error: v.error || "", configured: v.configured !== false }); vslPaint();
}
window.vizierRecLocal = on => { vslS.on = on === undefined ? !vslS.on : !!on; vslS.local = Date.now(); vslS.error = ""; vslPaint(); };   // main.rs, before its POST
window.vizierRecServer = v => { if (v && typeof v === "object") { vslS.local = 0; vslFromServer(v); } };     // main.rs, the POST's answer
window.vizierRecToggle = async (src = "page") => {   // the SETTINGS row (and a click on the REC pill)
  window.vizierRecLocal();
  try { const j = await postJSON("vsl", { on: vslS.on, src }); window.vizierRecServer(j); }
  catch (e) { vslS.error = e.message; vslS.local = 0; vslPaint(); }
};
function drawDesks() {
  const P = panel.desks, d = P.data, el = $("p-desks"), list = (d && d.desks) || [];
  P.sel = Math.max(0, Math.min(Math.max(0, list.length - 1), P.sel));
  let head = !d ? `<div class="msg">reading the desks…</div>` : d.configured === false ? `<div class="msg">No desks are configured on this server (VIZIER_DESKS_CMD).</div>`
    : d.error ? `<div class="msg err">${esc(d.error)}</div>` : !list.length ? `<div class="msg">No desks.</div>` : "";
  el.innerHTML = staleLine(P) + head + (P.err ? `<div class="msg ${P.ok ? "" : "err"}">${esc(P.err)}</div>` : "") + list.map((x, i) =>
    `<div class="row${i === P.sel ? " sel" : ""}" data-i="${i}"><span class="k">${esc(x.agent || "")}</span><span class="v">${esc(x.name || x.id)}${x.detail ? ` <span style="color:var(--dim)">· ${esc(x.detail)}</span>` : ""}</span><span class="h">${i === P.sel ? "→ open in the desk viewer" : ""}</span></div>`).join("");
  el.querySelectorAll(".row").forEach(x => x.onclick = () => { P.sel = +x.dataset.i; panelChange(1, true); });
}
async function loadDesks() { await readPanel("desks", "desks", m => ({ error: m })); if (mode === "desks") drawDesks(); }
async function openDesk() {
  const P = panel.desks, x = ((P.data && P.data.desks) || [])[P.sel]; if (!x) return;
  P.ok = true; P.err = `Opening ${x.name || x.id}…`; drawDesks();
  try { const j = await postJSON("desks/open", { id: x.id }); P.ok = true; P.err = `${x.name || x.id}: opened (${j.s} s)`; }
  catch (e) { P.ok = false; P.err = `${x.name || x.id}: ${e.message}`; }
  drawDesks();
}
function ago(iso) { const t = Date.parse(iso || ""); if (!t) return ""; const m = Math.round((Date.now() - t) / 60000); return m < 1 ? "just now" : m < 120 ? m + " min ago" : Math.round(m / 60) + " h ago"; }
function drawAgents() {
  const d = panel.agents.data, el = $("p-agents"), list = (d && d.agents) || [];
  el.innerHTML = staleLine(panel.agents) + (!d ? `<div class="msg">reading the team…</div>` : d.configured === false ? `<div class="msg">Agent status is not configured on this server (VIZIER_AGENTS_DIR).</div>`
    : !list.length ? `<div class="msg">No agent status files.</div>` : list.map(a =>
    `<div class="row"><span class="k"><span class="dot ${esc(a.health)}"></span>${esc(a.agent)}</span><span class="v">${esc(a.doing || (a.reasons || []).join("; ") || a.health)}</span><span class="h">${esc(ago(a.at))}</span></div>`).join(""));
}
async function loadAgents() { await readPanel("agents", "agents", m => ({ agents: [], error: m })); if (mode === "agents") drawAgents(); }
let tsCur = 0, tsSent = "", tsSentAt = 0, tsFlat = null, tsFlatOf = null;
function reportTs() {   // where his keys left him (POST /prompter/position): Eagle follows from it. With the sync worker it is an outbox message: no fetch on the key press
  const d = panel.tscript.data; if (!d) return;
  if (tsFlatOf !== d) { tsFlat = (d.sections || []).flatMap(x => x.lines); tsFlatOf = d; }
  const n = tsFlat.length; if (!n) return;
  if (tsCur > n - 1) tsCur = n - 1;   // the script got shorter under the cursor
  const body = JSON.stringify({ part: 1, parts: 1, title: d.title || d.source || "speaker script", line: tsCur + 1, lines: n, text: (tsFlat[tsCur] || {}).text || "" });
  if (qw) { if (body !== tsSent) { tsSent = body; qw.postMessage({ t: "pos", body }); } return; }   // the worker re-sends an unchanged one every 5 s
  // unchanged: re-sent at most every 5 s, so a restarted server learns the cursor (it does not count as a move)
  if (body === tsSent && Date.now() - tsSentAt < 5000) return; tsSent = body; tsSentAt = Date.now();
  api("prompter/position", { method: "POST", headers: { "Content-Type": "application/json" }, body }).catch(() => {});
}
// the line he is on, moved ONLY by his keys (Up / Down); nothing else moves it
const tsLines = d => ((d && d.sections) || []).reduce((n, s) => n + s.lines.length, 0);
// Who says it (the reader 2026-11-22): every section heading carries a speaker tag. a [Name] section (any tag but [AI voice]) is the reader's lines; [AI voice] sections are
// the voice agent's (dim, not to be read); HANDOFF is amber and he stays silent. A regular take is all reader sections.
function roleOf(title) {
  return /^\s*\[AI voice\]/i.test(title) ? { msg: "aisay", row: "ai" } : /^\s*\[[^\]]+\]/.test(title) ? { msg: "ysay", row: "you" } : /^\s*\d*\s*·?\s*HANDOFF:/i.test(title) ? { msg: "handsay", row: "hand" } : { msg: "", row: "" };
}
// The header every tab carries, from GET /speaker-script. The diagram and the working app are plain Chrome tabs the take driver opens, never Vizier tabs.
async function loadHdr() {
  if (mode === "tscript" || LQ.ready || LOCAL) return;   // loadTscript reads the same speaker-script every 2 s and draws the header from it
  const g = scriptGen;
  let d; try { d = await getJSON("speaker-script"); } catch { return; }
  if (g === scriptGen) drawHdr(d);
}
// a section heading's read-time ("Intro (17 s)") is a producer note, not something he reads (ask 4352)
const SECS_RE = /\s*\(\s*~?\d+(?:\.\d+)?\s*(?:s|sec|secs|seconds?)\s*\)\s*$/i;
let hdrHtml = null;
function drawHdr(d) {
  // ONE line, one layout, fixed height (Tyler 12-05): VSL chip + the server's label "<Type> · <job title> · #<last4>".
  // Never a section heading ("# 1 Hook"): no label means the job name, else nothing but the chip.
  const h = $("jobhdr"), lb = (d.label && d.label.label) || d.job || "";
  const redo = d.redo ? ` \u00b7 REDO: ${String(d.redo).replace(/^Redo:\s*/i, "")}` : "";
  // Tyler 2026-11-26 (ask 4352, UTO-12901): "Make the text fit for the green top section and there's no need for (VSL # Intro (17 s))".
  // The bar shows the label only (no "# Intro (17 s)" section heading, no read-time), and the label is sized to fit the bar, never cut off.
  const txt = String(lb + redo).replace(/^#+\s*/, "").replace(SECS_RE, "");
  const html = d.title || txt ? `<span class="vslk">VSL</span> ${esc(txt).replace(/(\s\u00b7\s)(#\w+)$/, '$1<span class="jtag">$2</span>')}` : "";
  if (html === hdrHtml) return; hdrHtml = html;   // an unchanged header is not rebuilt (the press path touches the DOM as little as it can)
  h.innerHTML = html;
  h.title = (d.source ? d.source + " \u00b7 " : "") + "the VSL being recorded";
  requestAnimationFrame(fitHdr);   // measured in the next frame, never inside the key handler
}
// One line, fixed height (Tyler 12-05), and the whole label visible (ask 4352): step the font down until the text fits the bar.
const HDR_PX = 17, HDR_MIN_PX = 11;
function fitHdr() {
  const h = $("jobhdr"); if (!h || !h.firstChild || !h.clientWidth) return;   // hidden (another tab): fitted when it is drawn again
  let px = HDR_PX; h.style.fontSize = px + "px";
  while (px > HDR_MIN_PX && h.scrollWidth > h.clientWidth + 1) { px -= 1; h.style.fontSize = px + "px"; }
}
window.addEventListener("resize", () => requestAnimationFrame(fitHdr));
let tsRows = [], tsRole = [], tsRest = null;
const FIRST_ROWS = 14;   // a new script draws its first screenful in the key handler, the rest in the next frame (a long script is not parsed under the key press)
function drawTscript(fresh) {   // the CURRENT line (the one he is reading) is lit; no next-line marker; nothing scrolls by itself
  // fresh = a new script: no scrollTop read or write here (that forces a layout inside the key handler); showScript scrolls to the top in the next frame
  const d = panel.tscript.data, el = $("p-tscript"), top = fresh ? 0 : el.scrollTop;
  tsRole = []; tsRest = null;
  const rowHtml = (r, i, text) => { const cur = i === tsCur;
    return `<div class="row${cur ? " sel cur" : i < tsCur ? " done" : i === tsCur + 1 ? " next" : " later"} ${r.row}" data-i="${i}" style="${r.row ? "" : "font-size:22px"}"><span class="h lm">${cur ? "▶" : ""}</span><span class="v">${esc(text)}</span></div>`; };
  if (!d || d.error || !(d.sections || []).length) {
    el.innerHTML = staleLine(panel.tscript) + (!d ? `<div class="msg">reading the script…</div>` : d.error ? `<div class="msg err">${esc(d.error)}</div>`
      : `<div class="msg">No script${d.configured ? "" : " (VIZIER_SPEAKER_SCRIPT is not set)"}.</div>`); tsRows = [];
  } else {
    const parts = []; let i = -1;   // [html, row index or -1]: the headings and the rows, in order
    for (const s of d.sections) { const r = roleOf(s.title);
      parts.push([`<div class="msg ${r.msg}" style="${r.msg ? "" : "color:var(--hi);"}margin-top:12px">${esc(s.title.replace(/^\d+\s*·\s*/, "").replace(SECS_RE, ""))}</div>`, -1]);
      for (const l of s.lines) { i++; tsRole[i] = r.row; parts.push([r, i, l.text]); } }
    const build = (a, b) => parts.slice(a, b).map(x => x.length === 2 ? x[0] : rowHtml(x[0], x[1], x[2])).join("");
    const cut = fresh && i + 1 > FIRST_ROWS ? parts.findIndex(x => x.length === 3 && x[1] === FIRST_ROWS) : parts.length;
    el.innerHTML = staleLine(panel.tscript) + build(0, cut);
    if (cut < parts.length) { const gen = scriptGen; tsRest = () => { if (gen !== scriptGen || tsRest === null) return; tsRest = null; el.insertAdjacentHTML("beforeend", build(cut, parts.length)); tsRows = Array.from(el.querySelectorAll(".row[data-i]")); }; requestAnimationFrame(() => tsRest && tsRest()); }
    tsRows = Array.from(el.querySelectorAll(".row[data-i]"));
  }
  if (!fresh) el.scrollTop = top;
}
// A key or a click moves the line: class toggles on the few rows it touches (no rebuild, nothing measured), then ONE scroll in the next frame.
function tsRowClass(i) { const x = tsRows[i]; if (!x) return; const cur = i === tsCur;
  x.className = "row" + (cur ? " sel cur" : i < tsCur ? " done" : i === tsCur + 1 ? " next" : " later") + (tsRole[i] ? " " + tsRole[i] : "");
  const m = x.firstChild; if (m && (m.textContent === "▶") !== cur) m.textContent = cur ? "▶" : ""; }
function tsSetCur(n) { const from = tsCur; tsCur = n; if (!tsRows.length) return;
  for (let i = Math.max(0, Math.min(from, n) - 1); i <= Math.min(tsRows.length - 1, Math.max(from, n) + 1); i++) tsRowClass(i); }
let pinWant = false;
function tsPinSoon() { if (pinWant) return; pinWant = true; requestAnimationFrame(() => { pinWant = false; tsPin(); }); }
$("p-tscript").addEventListener("click", ev => { const x = ev.target.closest && ev.target.closest(".row[data-i]"); if (!x) return; tsSetCur(+x.dataset.i); tsPinSoon(); reportTs(); });   // a click moves the line too
// A read that started before the script on screen changed is dropped (scriptGen), so a slow 2 s poll never puts the old one back.
let scriptGen = 0;
async function loadTscript() {
  const P = panel.tscript, g = scriptGen;
  if (LQ.ready || (LOCAL && !(LQ.whole && !LQ.rows.size))) return;   // the local queue (the worker, once started) owns the screen: a script drawn from the file would be one the first Next cannot move from
  // ...except an EMPTY queue (the whole queue arrived with no script in it): the speaker-script file, never a blank screen (the smoke
  // test's server holds only that file; UTO-14403). The first script that reaches the queue takes the screen over (applyDelta -> showLocal).
  await readPanel("tscript", "speaker-script", m => ({ sections: [], error: m }));
  if (g !== scriptGen) { P.data = queueShown; return; }
  if (mode === "tscript") { if (P.data && P.data.title) { drawHdr(P.data); keep("script", P.data); } drawTscript(); reportTs(); }
}
// ---------- the script queue: every script is loaded on the server ahead of time; Next shows the next one at once ----------
// Right / Left (global while Vizier is visible) or the buttons. The answer to POST /queue/go carries the whole script, so
// one round trip draws it. GET /queue is polled so a load or another window's move shows here too.
let queueShown = null, queueSeq = -1, queueN = 0, queueBusy = false, queuePinned = null;
const lite = () => !!(health.caps && health.caps.includes("queue-lite"));   // only a server that says so gets ?lite=1 (either may deploy first)
// the last good script and queue head survive a reload, so a reload on a bad link never lands on an empty screen
const keep = (k, v) => { try { localStorage.setItem("vizier.last." + k, JSON.stringify(v)); } catch {} };
const kept = k => { try { return JSON.parse(localStorage.getItem("vizier.last." + k)); } catch { return null; } };
// Single-script pin mode (a recording session): one script stays on screen; Next / Right and Left step ITS lines, never another script.
const ICON_PIN = `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>`, ICON_NEXT = `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>`;   // Lucide (ISC)
function setPinned(p) {
  queuePinned = p || null;
  $("qpin").classList.toggle("on", !!queuePinned);
  $("qpin").innerHTML = ICON_PIN + (queuePinned ? " Pinned" : " Pin");
  $("qnext").innerHTML = (queuePinned ? "Next line " : "Next ") + ICON_NEXT;
  $("qnext").title = queuePinned ? "the next line of the pinned script (Right)" : "the next script (Right)";
  $("qprev").title = queuePinned ? "the line before (Left)" : "the script before (Left)";
}
function drawQueue(q) {   // the server's own queue head (a server that does not send views)
  queueN = q.count; queueSeq = q.seq; $("qnav").hidden = !q.count; setPinned(q.pin); keep("queue", { count: q.count, seq: q.seq, pos: q.pos, ready: q.ready, showing: q.showing });
  const m = (q.showing && q.showing.meta) || {}, t = m.table;
  // "<Type> · <company> · <job> · <true length>" from the producer's metadata, then its script-to-screen table (or why the script is held)
  $("qlabel").textContent = [m.label, q.showing && q.showing.state === "held" ? `HELD: ${m.held || "incomplete"}`
    : t ? `table ${t.probed}/${t.rows} rows on screen, ${t.actions} actions` : ""].filter(Boolean).join(" · ");
  $("qpos").textContent = q.showing ? `${q.pos + 1} / ${q.count}${q.showing.state === "recorded" ? " ✓ recorded · waiting to send" : q.showing.state === "redo" ? " redo" : ""}` : `${q.ready} ready`;
}
function showScript(d) {
  if (d && d.sections && !LQ.ready) keep("script", d);   // the local-first copy lives in IndexedDB (written by the worker), never in localStorage on a press
  scriptGen++; queueShown = d; panel.tscript.data = d; panel.tscript.stale = ""; tsCur = 0; tsSent = ""; handoffAt = 0;
  drawHdr(d); performance.mark("vz:hdr"); drawTscript(true); performance.mark("vz:rows"); requestAnimationFrame(() => { $("p-tscript").scrollTop = 0; }); reportTs(); performance.mark("vz:reported");
}
// ---------- local-first queue: an arrow press never crosses the network, touches storage or measures layout ----------
// The queue (every script with its drawn view) lives in IndexedDB and in memory (LQ.rows). qsync.js, a Web Worker, owns everything slow: it pulls
// GET /queue?views=1&since=<rev> (a 304 costs a header; a change sends only the scripts that changed), parses it, writes IndexedDB and posts the delta here;
// it also sends the outbox. A press picks the next script from the LOCAL order, draws it in the same task and posts one message to the worker
// ({cid, id}: the server de-duplicates by cid). Ra owns content and order (REDO last, otherwise newest posted first); this laptop owns the cursor.
// The script on screen is PINNED: a delta never swaps it (a newer text only shows "newer script ready"); Next reads the order's head at the moment of the press.
// Header: "4 of 82" + To record / Recorded / Redo: his place among every script not yet sent (playlist-style position, as YouTube / Spotify show "3 / 81"); a new script just grows the total.
const LQ = { rows: new Map(), order: [], rev: -1, cur: null, shownRow: null, shown: new Set(), hist: [], base: null, ready: false, newer: false, seenAt: 0, whole: false };
let outbox = [], cidN = 0, qw = null;
let LOCAL = !!(window.indexedDB && window.Worker);   // the local-first path owns the screen from the first tick: the file-reading pollers stay quiet (false again if the worker cannot start)
const IDB = () => new Promise((res, rej) => { const o = indexedDB.open("vizier-lq", 1); o.onupgradeneeded = () => { o.result.createObjectStore("rows", { keyPath: "id" }); o.result.createObjectStore("meta"); }; o.onsuccess = () => res(o.result); o.onerror = () => rej(o.error); });
const idbReq = r => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
async function idbLoad() {
  const db = await IDB(), t = db.transaction(["rows", "meta"]), rows = await idbReq(t.objectStore("rows").getAll());
  return { rows, q: await idbReq(t.objectStore("meta").get("q")), ui: await idbReq(t.objectStore("meta").get("ui")) };
}
let saveT = 0;
function saveUiSoon() {   // the cursor, outbox and base: one small idle write, never inside a key handler
  if (saveT) return;
  saveT = setTimeout(async () => { saveT = 0; try { const db = await IDB(); db.transaction("meta", "readwrite").objectStore("meta").put({ cur: LQ.cur, row: LQ.shownRow, outbox, seenAt: Date.now(), shown: [...LQ.shown], hist: LQ.hist.slice(-50),
    base: LQ.base && { ids: [...LQ.base.ids], done: [...LQ.base.done], at: LQ.base.at } }, "ui"); } catch {} }, 250);
}
addEventListener("pagehide", () => { if (saveT) { clearTimeout(saveT); saveT = 0; saveUiSoon(); } });
const SESSION_GAP = 3 * 3600 * 1000;   // away longer than this: a new session (the base is locked afresh and the cursor starts at the head, the newest script)
function lockBase() { LQ.base = { ids: new Set(LQ.order.filter(id => (LQ.rows.get(id) || {}).state !== "recorded")), done: new Set(), at: Date.now() }; saveUiSoon(); }
window.vizierState = () => ({ ready: LQ.ready, rows: LQ.rows.size, order: LQ.order.length, rev: LQ.rev, local: LOCAL, worker: !!qw, outbox: outbox.length, cur: LQ.cur });   // headless checks (losstest prints it on a slow press)
window.vizierResetBase = () => { lockBase(); drawLocal(); };
function counts() {
  const b = LQ.base; if (!b) return { n: 0, m: 0, k: 0 };
  let m = 0, k = 0;
  for (const id of b.ids) { const r = LQ.rows.get(id); if (r && r.state !== "recorded" && !b.done.has(id)) m++; }
  for (const [id, r] of LQ.rows) if (r.state !== "recorded" && !b.ids.has(id)) k++;
  return { n: b.done.size, m, k };
}
function drawLocal() {   // the queue strip, from memory
  const it = LQ.shownRow || LQ.rows.get(LQ.cur), live = LQ.rows.get(LQ.cur) || it, m = (it && it.meta) || {}, t = m.table, c = counts();
  queueN = LQ.rows.size; $("qnav").hidden = !LQ.rows.size && !it;
  $("qlabel").textContent = [m.label, it && it.state === "held" ? `HELD: ${m.held || "incomplete"}` : t ? `table ${t.probed}/${t.rows} rows on screen, ${t.actions} actions` : ""].filter(Boolean).join(" · ");
  { const live2 = live || it, ids = LQ.order.filter(id => LQ.rows.has(id)), at = live2 ? ids.indexOf(live2.id) : -1;   // "4 of 82" = his place in every script not yet SENT (a recorded one stays until its VSL is sent)
    const word = !live2 ? "" : live2.state === "recorded" ? "Recorded" : live2.state === "redo" ? "Redo" : live2.state === "held" ? "Held" : "To record";
    $("qpos").innerHTML = `<span class="qn">${at >= 0 ? at + 1 : "\u2013"} of ${ids.length}</span>${word ? ` <span class="qw qw-${esc(word.toLowerCase().replace(" ", ""))}">${word}</span>` : ""}${LQ.newer ? " \u00b7 newer script ready" : ""}${outbox.length ? ` \u00b7 queued ${outbox.length}` : ""}`; }
}
function showLocal(row) {   // the cursor lands on a row: its drawn script goes on screen and stays there
  if (!row || !row.view) return false;
  performance.mark("vz:show " + row.id);
  LQ.cur = row.id; LQ.shownRow = row; LQ.newer = false; LQ.ready = true; LQ.shown.add(row.id);
  showScript(row.view); performance.mark("vz:script drawn"); drawLocal(); performance.mark("vz:strip drawn"); return true;
}
function stepFrom(step) {   // the neighbour of the script on screen in the list's own (stable) order: nothing is skipped
  const ids = LQ.order.filter(id => LQ.rows.has(id) && LQ.rows.get(id).view), at = ids.indexOf(LQ.cur);
  const i = at < 0 ? (step < 0 ? ids.length - 1 : 0) : at + step;
  return i >= 0 && i < ids.length ? LQ.rows.get(ids[i]) : null;
}
function nextHead() { return stepFrom(1); }   // a cold start (nothing on screen) lands on the first
function queueGo(step) {
  if (queuePinned) { if (mode === "tscript") panelStep(step < 0 ? -1 : 1); return; }
  performance.mark("vz:go " + (LQ.ready ? "local" : "remote") + (qw ? "" : " noworker"));
  if (!qw || !LQ.ready) return queueGoRemote(step);
  let hit = null;
  hit = stepFrom(step);
  if (!hit) { $("qpos").textContent = step < 0 ? "first script" : "last script"; return; }
  const t0 = performance.now();
  if (step > 0 && LQ.cur) LQ.hist.push(LQ.cur);
  const e = { cid: Date.now().toString(36) + "-" + (++cidN) + "-" + Math.random().toString(36).slice(2, 6), id: hit.id, n: Date.now() * 1000 + cidN };
  outbox.push(e); qw.postMessage({ t: "go", e }); performance.mark("vz:posted");
  showLocal(hit); gotoSeq = -1; saveUiSoon();
  requestAnimationFrame(() => { window.vizierQueueLoad = { id: hit.id, ms: Math.round(performance.now() - t0), local: true }; });
}
function applyDelta(d) {   // a pull from the worker: rows and order only. The cursor and the script on screen never move here.
  performance.mark("vz:delta " + (d.partial ? "partial " : d.full ? "full " : "") + d.items.length);
  const b = LQ.base;
  if (d.full && !d.partial) LQ.rows.clear();
  for (const r of d.items) {
    const was = LQ.rows.get(r.id);
    if (b && r.state === "recorded" && (b.ids.has(r.id) || (was && was.state !== "recorded"))) { b.ids.add(r.id); b.done.add(r.id); }   // a pass: counted done once
    LQ.rows.set(r.id, r);
  }
  const keep = new Set(d.order); if (!d.partial) for (const id of LQ.rows.keys()) if (!keep.has(id)) LQ.rows.delete(id);
  LQ.order = d.order; if (!d.partial) { LQ.rev = d.rev; LQ.whole = true; }   // whole: the worker has the server's whole queue (maybe empty)
  if (!LQ.base && !d.partial) lockBase();   // the base is locked on a whole queue, never on the head-first partial
  const cur = LQ.cur && LQ.rows.get(LQ.cur);
  if (LQ.cur && LQ.shownRow && cur && cur.sha !== LQ.shownRow.sha) LQ.newer = true;   // newer text for the script on screen: told, never swapped
  if (!LQ.ready || !LQ.cur) { const pick = (d.current && LQ.rows.get(d.current)) || nextHead(); if (pick && !LQ.ready) { setMode(); showLocal(pick); } }
  else drawLocal();
}
let spawnFails = 0;
// Watchdog (2026-12-07: "the WebView went stale at 08:58 and kept showing the old list"): the worker pulls the queue every 1-6 s and
// says "link" on each answer. No answer for 20 s = the worker is wedged or dead: a new one takes over from the page's own copy;
// still none 60 s later = the page itself is stale: it reloads (the cache on screen comes back from IndexedDB, same script, same line).
setInterval(() => {
  if (!LOCAL || !qw) return;
  const age = Date.now() - (link.ok || pageT0);
  if (age > 80000 && Date.now() - lastReload > 60000) { try { sessionStorage.setItem("vz-reload", String(Date.now())); } catch {} console.log("[vizier] queue watchdog: no answer for " + Math.round(age / 1000) + " s, reloading"); location.reload(); }
  else if (age > 20000 && Date.now() - lastRespawn > 20000) { lastRespawn = Date.now(); console.log("[vizier] queue watchdog: no answer for " + Math.round(age / 1000) + " s, new worker"); const old = qw; qw = null; try { old.terminate(); } catch {} startSync({ rows: [...LQ.rows.values()], q: LQ.rev >= 0 ? { rev: LQ.rev } : null }); }
}, 5000);
const pageT0 = Date.now(); let lastRespawn = 0, lastReload = (() => { try { return +sessionStorage.getItem("vz-reload") || 0; } catch { return 0; } })();
document.addEventListener("visibilitychange", () => { if (!document.hidden && qw) qw.postMessage({ t: "poke" }); });
window.addEventListener("focus", () => { if (qw) qw.postMessage({ t: "poke" }); });
function startSync(st) {   // after the page knows its server: the worker starts, the cache (if any) is on screen already
  let w;
  try { w = new Worker("qsync.js"); } catch { qw = null; LOCAL = false; return; }
  qw = w;
  w.onmessage = ev => {
    const m = ev.data; spawnFails = 0;
    if (m.t === "delta") applyDelta(m);
    else if (m.t === "acked") { outbox = outbox.filter(x => x.n > m.n); drawLocal(); saveUiSoon(); }
    else if (m.t === "link") { link.ok = Date.now(); link.err = ""; link.fails = 0; }
  };
  // the script of the worker itself comes over the same bad link: a failed load (a reset) is tried again, with backoff; after 6 in a row the old file-reading path takes over
  w.onerror = ev => { if (qw !== w) return; try { ev.preventDefault && ev.preventDefault(); } catch {} qw = null; if (++spawnFails > 6) { LOCAL = false; return; }
    setTimeout(() => startSync({ rows: [...LQ.rows.values()], q: LQ.rev >= 0 ? { rev: LQ.rev } : null }), Math.min(5000, 300 * 2 ** spawnFails)); };
  w.postMessage({ t: "init", server: SERVER, rev: st && st.q ? st.q.rev : -1, have: !!(st && st.rows.length), outbox });
}
async function restoreLocal() {   // the last good queue from IndexedDB: a reload on a bad link (or no link) lands on the script, never on an empty screen
  if (!LOCAL) return null;
  let st; try { st = await idbLoad(); } catch { return { rows: [], q: null, ui: null }; }   // storage refused: the worker still pulls and the page draws from memory
  for (const r of st.rows) LQ.rows.set(r.id, r);
  if (st.q) { LQ.order = st.q.order; LQ.rev = st.q.rev; }
  const u = st.ui;
  if (u) {
    outbox = u.outbox || []; LQ.shown = new Set(u.shown || []); LQ.hist = u.hist || [];
    if (u.base && Date.now() - u.seenAt < SESSION_GAP) LQ.base = { ids: new Set(u.base.ids), done: new Set(u.base.done), at: u.base.at };
    const row = LQ.rows.get(u.cur) || u.row;
    if (row && row.view && Date.now() - u.seenAt < SESSION_GAP) { LQ.cur = row.id; LQ.shownRow = u.row && u.row.id === row.id ? u.row : row; setMode(); showLocal(LQ.shownRow); }
  }
  return st;
}
async function queuePin() {
  if (queueBusy || !queueN) return;
  const q = await getJSON("queue"), id = queuePinned ? null : (q.showing && q.showing.id) || q.current;
  if (!queuePinned && !id) { $("qpos").textContent = "no queued script on screen to pin"; return; }
  queueBusy = true;
  try {
    const r = await api("queue/pin", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) });
    const j = await r.json();
    if (!r.ok) { $("qpos").textContent = j.error || "pin refused"; return; }
    setPinned(j.pin); drawQueue(j); if (j.speaker && j.speaker.sha !== (panel.tscript.data || {}).sha) showScript(j.speaker);
  } catch (e) { $("qpos").textContent = "server unreachable"; }
  finally { queueBusy = false; }
}
async function queueGoRemote(step) {   // a server that does not send views: the old round trip
  if (queueBusy || !queueN) return;
  queueBusy = true; const t0 = performance.now();
  try {
    const r = await api("queue/go", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(lite() ? { step, lite: true } : { step }) }, 10000);
    const j = await r.json();
    if (!r.ok) { $("qpos").textContent = j.error || "no script"; return; }
    drawQueue(j); showScript(j.speaker); gotoSeq = -1;
    requestAnimationFrame(() => { window.vizierQueueLoad = { id: j.current, ms: Math.round(performance.now() - t0) }; });
  } catch (e) { $("qpos").textContent = "reconnecting · press again"; }   // the script on screen stays
  finally { queueBusy = false; }
}
async function pollQueue() {   // only without the worker (no IndexedDB / Worker): the server's own queue head
  if (LOCAL) return;
  const q = await getJSON(lite() ? "queue?lite=1" : "queue");
  if (q.seq !== queueSeq && !queueBusy) { const moved = queueSeq >= 0; drawQueue(q); if (moved && q.showing && q.showing.sha !== (panel.tscript.data || {}).sha) showScript(await getJSON("speaker-script")); }
}
$("qnext").onclick = () => { goTab("tscript"); queueGo(1); }; $("qprev").onclick = () => { goTab("tscript"); queueGo(-1); };
$("qpin").onclick = () => { goTab("tscript"); queuePin(); };
// QC: GET /qc. The QA checklist the pipeline wrote and the last vsl_qa verdict. Read-only; nothing here is sent.
function drawQc() {
  const d = panel.qc.data, el = $("p-qc"), top = el.scrollTop, v = d && d.verdict;
  el.innerHTML = staleLine(panel.qc) + (!d ? `<div class="msg">reading the QC…</div>` : d.error ? `<div class="msg err">${esc(d.error)}</div>`
    : !d.configured ? `<div class="msg">No QC (VIZIER_QC_FILE and VIZIER_QA_VERDICT are not set).</div>`
    : `<div class="msg">${v ? "vsl_qa: " + esc(v.verdict || "?") + (v.at ? " · " + esc(ago(String(v.at)) || String(v.at)) : "") + (v.file ? " · " + esc(v.file) : "") : "vsl_qa: no verdict yet"}</div>`
      + ((v && v.findings) || []).map(f => `<div class="row"><span class="k"><span class="dot bad"></span>finding</span><span class="v">${esc(typeof f === "string" ? f : JSON.stringify(f))}</span></div>`).join("")
      + (d.checklist.length ? d.checklist.map(c => `<div class="row"><span class="k"><span class="dot ${c.pass === true ? "ok" : c.pass === false ? "bad" : "warn"}"></span>${esc(c.id || "")}</span><span class="v">${esc(c.text || "")}</span></div>`).join("") : `<div class="msg">No checklist.</div>`));
  el.scrollTop = top;
}
async function loadQc() { await readPanel("qc", "qc", m => ({ error: m })); if (mode === "qc") drawQc(); }
// APPROVAL: GET /approval. The gate report (6a copy, 6b provenance, 6c judge, 6d reference match), the references used, the
// diff from the last kept version and who approved it. Read-only: approving is POST /approve, never a key here.
function drawApproval() {
  const d = panel.approval.data, el = $("p-approval"), top = el.scrollTop;
  const gate = ([id, g]) => `<div class="row"><span class="k"><span class="dot ${g.pass ? "ok" : g.advisory ? "warn" : "bad"}"></span>${esc(id)}${g.advisory ? " (advisory)" : ""}</span><span class="v">${esc(g.pass ? "pass" : (g.findings || ["fail"])[0])}</span></div>`;
  el.innerHTML = staleLine(panel.approval) + (!d ? `<div class="msg">reading the approval…</div>` : d.error ? `<div class="msg err">${esc(d.error)}</div>`
    : !d.configured ? `<div class="msg">No script (VIZIER_SPEAKER_SCRIPT is not set).</div>`
    : `<div class="msg">${esc(d.source)} · ${esc(d.sha)} · ${d.approval.status === "approved" ? "APPROVED by " + esc(d.approval.approver) + " " + esc(ago(d.approval.at)) : "NOT APPROVED"}</div>`
      + `<div class="msg" style="color:var(--hi)">${d.ready.ok ? "Ready is allowed" : "Ready is refused"}</div>` + d.ready.refusals.map(r => `<div class="msg err">${esc(r)}</div>`).join("")
      + `<div class="msg" style="color:var(--hi);margin-top:12px">GATES</div>` + (Object.entries(d.gates).map(gate).join("") || `<div class="msg">No gate report.</div>`)
      + `<div class="msg" style="color:var(--hi);margin-top:12px">REFERENCES</div>` + ((d.references || []).map(r => `<div class="row"><span class="k">${esc(r.id)}</span><span class="v">${esc(r.title || "")} · ${esc(r.status || "")} · ${esc(r.source || "")}</span></div>`).join("") || `<div class="msg">None.</div>`)
      + `<div class="msg" style="color:var(--hi);margin-top:12px">DIFF FROM THE LAST VERSION</div>` + (!d.diff.has_previous ? `<div class="msg">No earlier version.</div>` : !d.diff.lines.length ? `<div class="msg">Unchanged.</div>`
        : d.diff.lines.map(l => `<div class="row" style="font-size:15px"><span class="v" style="color:${l[0] === "+" ? "var(--ok,#6c6)" : l[0] === "-" ? "var(--bad,#e66)" : "inherit"}">${esc(l)}</span></div>`).join("")));
  el.scrollTop = top;
}
async function loadApproval() { await readPanel("approval", "approval", m => ({ error: m })); if (mode === "approval") drawApproval(); }
// ---------- Calendar tab (UTO-13840): Granola's "Coming up" (7 days) over past calls; Join opens the meeting, its Prep and starts listening ----------
// GET /calendar/upcoming is the server's one read of the calendar (read only); this page never talks to Google. A 1-minute alert shows on every tab for a
// meeting that has a video link. Join = POST /calendar/join (arms the event's Prep, opens the call so capture starts), then the meeting address opens in
// the browser (the app's open_url command; a plain page uses window.open).
let calData = null, calErr = "", calAt = 0, calBusy = "", calMsg = "", calPast = null, calOpenRec = null;
const calDismissed = new Set(), CAL_ALERT_MS = 60000;
const calZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };
const calAttr = v => esc(v).replace(/"/g, "&quot;");
async function calLoad() {
  try {
    const tz = calZone();
    calData = await api("calendar/upcoming?days=7" + (tz ? "&tz=" + encodeURIComponent(tz) : ""), {}, 20000).then(r => r.json()); calErr = "";
  } catch (e) { calErr = e.message || String(e); }
  calAt = Date.now(); calAlert(); if (mode === "cal") calDraw();
}
async function calLoadPast() {
  try { const j = await api("calls/recordings", {}, 10000).then(r => r.json()); calPast = (j.recordings || []).slice(0, 50); } catch { if (!calPast) calPast = []; }
  if (mode === "cal") calDraw();
}
function calOpen() { calDraw(); if (Date.now() - calAt > 30000) calLoad(); calLoadPast(); }
const calWhen = ep => { try { return new Date(ep * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); } catch { return ""; } };
function calDraw() {
  const el = $("p-cal"), top = el.scrollTop, d = calData;
  let h = "";
  if (calMsg) h += `<div class="msg">${esc(calMsg)}</div>`;
  if (!d && !calErr) h += `<div class="msg">reading the calendar…</div>`;
  else if (!d) h += `<div class="msg err">Cannot reach the server: ${esc(calErr)}</div>`;
  else if (d.calendar !== "ok") h += `<div class="msg ${d.calendar === "none" ? "" : "err"}">${d.calendar === "none" ? "No calendar connected" : "The calendar could not be read"}${d.error ? ": " + esc(d.error) : ""}</div>`;
  else if (!d.events.length) h += `<div class="msg">Nothing coming up in the next 7 days.</div>`;
  else for (const g of d.groups) {
    h += `<h3>${esc(g.name)}</h3>`;
    for (const e of g.events) {
      const sub = [e.attendees && e.attendees.length ? e.attendees.slice(0, 3).join(", ") + (e.attendees.length > 3 ? " +" + (e.attendees.length - 3) : "") : "", e.location && !e.join_url ? e.location : ""].filter(Boolean).join(" · ");
      h += `<div class="ev${e.now ? " now" : ""}"><span class="tm">${g.name === "Today" ? "" : esc(e.day_label.split(" ")[0]) + " "}${esc(e.time)}</span><span class="nm"><b>${esc(e.summary)}</b>${sub ? `<i>${esc(sub)}</i>` : ""}</span>`
        + (e.join_url ? `<button class="joinbtn" data-join="${calAttr(e.id)}"${calBusy ? " disabled" : ""}>${calBusy === e.id ? "Joining…" : "Join"}</button>` : "") + `</div>`;
    }
  }
  if (d && d.calendar === "ok") h += `<div class="note">Times in ${esc(d.tz)} · declined events, focus time and out of office are hidden · read only · updated ${new Date(calAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>`;
  h += `<h3>Past calls</h3>`;
  if (calPast === null) h += `<div class="note">reading past calls…</div>`;
  else if (!calPast.length) h += `<div class="note">No recorded calls yet. A call you join from here is recorded and listed here.</div>`;
  else for (const r of calPast) {
    h += `<div class="past" data-rec="${calAttr(r.id)}" style="cursor:pointer"><span class="tm">${esc(r.started_at ? calWhen(r.started_at) : r.id)}</span><span>${esc(r.title || "(untitled call)")} · ${r.lines} lines</span></div>`;
    if (calOpenRec && calOpenRec.id === r.id) h += `<div class="note" style="white-space:pre-wrap;max-height:40vh;overflow-y:auto">${calOpenRec.body}</div>`;
  }
  el.innerHTML = h; el.scrollTop = top;
  el.querySelectorAll("[data-join]").forEach(b => b.onclick = () => calJoin(b.dataset.join));
  el.querySelectorAll("[data-rec]").forEach(b => b.onclick = () => calToggleRec(b.dataset.rec));
}
async function calToggleRec(id) {
  if (calOpenRec && calOpenRec.id === id) { calOpenRec = null; return calDraw(); }
  calOpenRec = { id, body: "reading…" }; calDraw();
  try {
    const c = await api("calls/recordings/" + encodeURIComponent(id), {}, 10000).then(r => r.json());
    const pc = c.postcall && (c.postcall.summary || c.postcall.text);
    calOpenRec = { id, body: (pc ? "Summary\n" + esc(String(pc)) + "\n\n" : "") + "Transcript\n" + (c.lines || []).map(l => esc((l.speaker || "") + ": " + (l.text || ""))).join("\n") };
  } catch (e) { calOpenRec = { id, body: "could not read it: " + esc(e.message || e) }; }
  calDraw();
}
async function calOpenUrl(url) {
  if (!/^https:\/\//i.test(url)) return;
  try { if (window.__TAURI__) return await window.__TAURI__.core.invoke("open_url", { url }); } catch (e) { console.error(e); }
  window.open(url, "_blank", "noopener");
}
async function calJoin(id) {
  if (calBusy) return;
  calBusy = id; calMsg = ""; calDraw();
  try {
    const j = await api("calendar/join", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) }, 20000).then(r => r.json());
    if (j.ok === false || j.error) calMsg = j.error || "Join failed";
    else {
      if (j.join_url) await calOpenUrl(j.join_url);
      calMsg = j.started ? "" : (j.reason || "The meeting opened; listening did not start.");
      calDismissed.add(id);
      if (j.started) goTab("calls");
    }
  } catch (e) { calMsg = "Join failed: " + (e.message || e); }
  calBusy = ""; calAlert(); if (mode === "cal") calDraw();
}
// The alert: from 1 minute before until the meeting ends, for the first meeting that has a video link; on every tab, dismissable.
function calAlert() {
  const el = $("calalert"), now = Date.now();
  const e = calData && calData.events && calData.events.find(x => x.join_url && !x.all_day && !calDismissed.has(x.id)
    && Date.parse(x.start) - now <= CAL_ALERT_MS && Date.parse(x.end) > now);
  if (!e) { el.hidden = true; return; }
  const secs = Math.round((Date.parse(e.start) - now) / 1000), when = secs > 90 ? "in " + Math.ceil(secs / 60) + " min" : secs > 0 ? "in " + secs + " s" : "now";
  el.hidden = false;
  el.innerHTML = `<span>${esc(e.summary)} starts ${when}</span><button data-j>Join</button><button class="x" data-x title="dismiss">Dismiss</button>`;
  el.querySelector("[data-j]").onclick = () => calJoin(e.id);
  el.querySelector("[data-x]").onclick = () => { calDismissed.add(e.id); calAlert(); };
}
setInterval(() => { if (calData) calAlert(); }, 10000);
setInterval(calLoad, 300000);   // the 5-minute poll; the tab also reads when it opens
setTimeout(calLoad, 2000);

function panelOpen(n) { ({ settings: () => { drawSettings(); loadSettings(); }, tscript: () => { drawTscript(); loadTscript(); }, qc: () => { drawQc(); loadQc(); }, approval: () => { drawApproval(); loadApproval(); } })[n](); }
// The selected row is kept on screen every time the selection moves (the user 2026-11-15: arrow-down moved the selection
// below the window and the list never followed). Only on a move: the 2 s redraw never pulls a list the wheel scrolled.
// The speaker script keeps the CURRENT row pinned at the TOP of the panel (with "nearest" the lit row sank to the
// bottom and the next one was out of view). pinDelta is the whole rule: how far to scroll so the row's top lands PIN_MARGIN under the panel's top.
const PIN_MARGIN = 12;
function pinDelta(rowTop, panelTop, margin) { return rowTop - panelTop - margin; }
function tsPin() { if (tsRest) tsRest(); const el = $("p-tscript"), r = tsRows[tsCur] || el.querySelector(".row.sel"); if (!r) return; el.scrollTop += pinDelta(r.getBoundingClientRect().top, el.getBoundingClientRect().top, PIN_MARGIN);
  if (!pinRetry) { pinRetry = true; requestAnimationFrame(() => { pinRetry = false; const r2 = tsRows[tsCur]; if (r2 && Math.abs(pinDelta(r2.getBoundingClientRect().top, el.getBoundingClientRect().top, PIN_MARGIN)) > 1) el.scrollTop += pinDelta(r2.getBoundingClientRect().top, el.getBoundingClientRect().top, PIN_MARGIN); }); } }   // one re-check: a late layout shift never leaves the line off the top
let pinRetry = false;
function selIntoView(id) { const r = $(id).querySelector(".row.sel"); if (r) r.scrollIntoView({ block: "nearest" }); }
// The hand-off (the user 2026-11-22): his Down key onto the first line of an [AI voice] section starts the voice agent and
// swaps his face card for the gold orb. Only Down, only when crossing from a line that is not [AI voice]; once per take
// (the server answers "already" after that). The orb swap goes straight to studiod on this machine (loopback, beside OBS).
const sectionAt = (d, i) => { let n = 0; for (const s of (d && d.sections) || []) { if (i < n + s.lines.length) return s; n += s.lines.length; } return null; };
const STUDIOD = () => (Q.get("studiod") || CFG.studiod || "http://127.0.0.1:17900").replace(/\/+$/, "");
let handoffAt = 0;
function maybeHandoff(from, to) {
  const d = panel.tscript.data, a = sectionAt(d, from), b = sectionAt(d, to);
  if (to <= from || !b || roleOf(b.title).row !== "ai" || (a && roleOf(a.title).row === "ai")) return false;
  if (Date.now() - handoffAt < 1500) return false; handoffAt = Date.now();
  // the orb: a simple text/plain POST needs no CORS preflight; studiod parses the JSON body whatever its type
  fetch(STUDIOD() + "/cmd", { method: "POST", mode: "no-cors", body: JSON.stringify({ id: "handoff-" + Math.floor(Date.now() / 60000), verb: "face orb" }) }).catch(() => {});
  api("handoff", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ section: b.title, line: to + 1 }) })
    .then(r => r.json()).then(j => { window.vizierHandoff = j; tl("handoff " + (j.already ? "(already fired this take)" : "fired") + ": " + b.title); }).catch(() => {});
  return true;
}
function panelStep(d) {
  if (mode === "tscript") { const n = tsLines(panel.tscript.data); if (!n) return; const was = tsCur; tsSetCur(Math.max(0, Math.min(n - 1, tsCur + d))); tsPinSoon(); reportTs(); maybeHandoff(was, tsCur); return; }
  if (mode === "qc") { $("p-qc").scrollTop += d * 80; return; }
  if (mode === "approval") { $("p-approval").scrollTop += d * 80; return; }
  panel[mode].sel += d; mode === "settings" ? drawSettings() : drawDesks();
  selIntoView(mode === "settings" ? "p-settings" : "p-desks");
}
function panelChange(d, enter) {
  if (mode === "tscript") return queueGo(d < 0 ? -1 : 1);
  if (mode === "settings") { if (!settingRows()[panel.settings.sel].ro) changeSetting(d); }
  else if (mode === "desks" && (d > 0 || enter)) openDesk();
}
every(1000, async () => { const b = (await getJSON("player/banner")).banner, el = $("clipbanner"); el.hidden = !b; if (b) el.textContent = "CLIP PLAYER: " + b.text; });
every(2000, loadHdr);
every(1000, pollQueue);
every(2000, () => mode === "settings" ? loadSettings() : mode === "tscript" ? loadTscript() : mode === "approval" ? loadApproval() : mode === "qc" ? loadQc() : null);
every(15000, () => mode === "desks" ? loadDesks() : null);
window.vizierPanels = { panel, settingRows, goTab };   // headless checks

// ---------- WS /feed: the link's heartbeat (frames: docs/openapi.yaml). Nothing is drawn from it: lines and bullets land on
// the Calls tab through GET /calls/state (the server writes POST /lines and POST /bullets there). ----------
let ws, feedUp = null, feedTry = 0;
const tl = m => { try { console.log(new Date().toISOString() +  + m); } catch {} };
function connect() {
  ws = new WebSocket(SERVER.replace(/^http/, "ws") + "/feed");
  // The feed coming back is the first sign the server is up again: re-read health and the open panel now instead of
  // waiting for their next tick, so a restart costs the restart and not one more poll period.
  ws.onopen = () => { feedTry = 0; link.ok = Date.now(); if (CFG.build) api("state/front", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tab: mode, build: CFG.build }) }).catch(() => {}); if (!feedUp) { feedUp = true; tl("feed linked to " + SERVER); pollHealth(); if (PANELS.includes(mode)) panelOpen(mode); } };
  // Full Jitter (the deployment's issue 15077): 100 ms doubling to a 5 s cap, a random point under it, reset on open. A
  // restarted server (~2 s) is back on the feed within one or two tries, and a long outage is retried every <=5 s.
  ws.onclose = () => { if (feedUp !== false) { feedUp = false; tl("feed lost: " + SERVER); } setTimeout(connect, Math.random() * Math.min(5000, 100 * 2 ** Math.min(feedTry++, 10))); };
  ws.onmessage = e => {
    const f = JSON.parse(e.data);
    if (f.type === "status" && /call .* live|call ended/.test(f.text)) pollHealth();
    else if (f.type === "goto" && f.seq > gotoSeq) { gotoSeq = f.seq; applyGoto(f); }   // POST /prompter/goto, pushed (no 120 ms poll)
  };
}

// ---------- CALL media: laptop camera + mic out (WHIP), the call's audio back in (WHEP); ----------
async function negotiate(pc, url) {
  await pc.setLocalDescription(await pc.createOffer());
  await new Promise(r => { if (pc.iceGatheringState === "complete") r(); pc.onicegatheringstatechange = () => pc.iceGatheringState === "complete" && r(); setTimeout(r, 1500); });
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/sdp" }, body: pc.localDescription.sdp });
  if (res.status !== 201) throw new Error(url + " HTTP " + res.status);
  await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
}
let pcs = [], cam = null, joining = false;
function leave() {
  joining = false; pcs.forEach(p => p.close()); pcs = [];
  if (cam) { cam.getTracks().forEach(t => t.stop()); cam = null; }
  $("callaudio").srcObject = null; $("media").textContent = ""; $("join").textContent = "Join call"; $("join").classList.remove("on");
}
async function join() {
  pcs.forEach(p => p.close()); pcs = []; joining = true;
  $("media").textContent = "starting…"; $("join").textContent = "Leave"; $("join").classList.add("on");
  try {
    cam = cam || await navigator.mediaDevices.getUserMedia({
      video: { width: 1280, height: 720, frameRate: 30 },
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const pub = new RTCPeerConnection();
    cam.getTracks().forEach(t => pub.addTransceiver(t, { direction: "sendonly" }));
    await negotiate(pub, MEDIA() + "/" + CAM_PATH() + "/whip");
    const play = new RTCPeerConnection();
    play.addTransceiver("audio", { direction: "recvonly" });
    play.ontrack = e => { $("callaudio").srcObject = e.streams[0] || new MediaStream([e.track]); };
    await negotiate(play, MEDIA() + "/" + CALL_PATH() + "/whep");
    if (!joining) { pub.close(); play.close(); return; }
    pcs = [pub, play];
    pub.onconnectionstatechange = () => {
      $("media").textContent = "camera " + pub.connectionState;
      if (joining && ["failed", "disconnected"].includes(pub.connectionState)) setTimeout(() => joining && join(), 1000);
    };
    $("media").textContent = "camera live";
  } catch (e) { $("media").textContent = "camera error: " + e.message; if (joining) setTimeout(() => joining && join(), 3000); }
}
$("join").onclick = () => { autoJoined = false; (pcs.length || joining) ? leave() : join(); };
// The camera goes out by itself (a user asked twice: "why does it say camera might be blocked? Just use my laptop
// camera."): while the server says a call wants it (/health cam_wanted) the app joins with no click, and it leaves
// only a join it made itself once that goes false. A click on Join call / Leave takes over until the next change.
let autoJoined = false, lastWanted = false;
function camStep(wanted, live, auto, last) {
  if (wanted === last) return "none";
  if (wanted && !live) return "join";
  if (!wanted && live && auto) return "leave";
  return "none";
}
function autoCam(wanted) {
  const a = camStep(wanted, !!(pcs.length || joining), autoJoined, lastWanted);
  lastWanted = wanted;
  if (a === "join") { autoJoined = true; join(); }
  else if (a === "leave") { autoJoined = false; leave(); }
}

// ---------- hidden from capture: always on, set and re-asserted by main.rs (no switch) ----------

// ---------- server URL ----------
$("gear").onclick = () => { $("srv").value = SERVER; $("cfg").classList.toggle("open"); };
$("srv-save").onclick = () => {
  const v = $("srv").value.trim().replace(/\/+$/, "") || DEFAULT();
  store.set("vizier.server", v); location.reload();
};

// ---------- `vizier.exe --selftest` (main.rs): prompter keys timed, mic opened once, report + picture written ----------
let selftested = false;
window.vizierSelftest = async () => {
  if (selftested) return; selftested = true;
  const out = [];
  const wait = ms => new Promise(r => setTimeout(r, ms));
  await wait(1500);
  out.push(`mode=${mode} title=${JSON.stringify($("title").textContent)} cur=${JSON.stringify(($("text").querySelector("p.cur") || {}).textContent || "")}`);
  out.push(`coach=${JSON.stringify($("coach").textContent)} link=${$("dot").className}`);
  // key -> frame latency through the real handler: synthetic keydowns, measured like real ones
  for (const k of ["p", "]", "PageDown", "PageUp", "[", "p"]) {
    document.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); await wait(120);
  }
  out.push("keys " + JSON.stringify(window.vizierKeyLatency()));
  // idle cost: animation frames the page asks for in 1 s while paused (0 = nothing competes with the cursor)
  let n = 0; const _r = window.requestAnimationFrame; window.requestAnimationFrame = cb => { n++; return _r.call(window, cb); };
  await wait(1000); window.requestAnimationFrame = _r; out.push(`idle frames/s=${n} playing=${playing}`);
  try {
    const s = await navigator.mediaDevices.getUserMedia({ audio: true });
    out.push("mic granted: " + s.getAudioTracks().map(t => t.label).join(", ")); s.getTracks().forEach(t => t.stop());
    const devs = await navigator.mediaDevices.enumerateDevices();
    out.push("devices: " + devs.map(d => `${d.kind}:${d.label || "?"}`).join(" | "));
  } catch (e) { out.push("mic error: " + e.name + " " + e.message); }
  try { await window.__TAURI__.core.invoke("selftest_report", { text: out.join("\n") }); } catch (e) { console.error(e); }
};

// ---------- BUILD: tail of the server's build log via GET /buildlog (VIZIER_BUILD_LOG) ----------
let buildOpen = false, buildLines = [];
async function buildlog() {
  const j = await api("buildlog?n=30").then(r => r.json()).catch(() => null);
  buildLines = (j && j.lines) || []; if (mode === "rec" && rtab === "context") showTab("context");   // CONTEXT is live
  if (!(mode === "rec" && rtab === "context")) { $("build").innerHTML = ""; $("build").classList.remove("on"); return; }   // the build log shows on CONTEXT only (the reader 2026-11-22: the stale BUILD line under the script)
  if (!j || !j.lines || !j.lines.length) { $("build").classList.remove("on"); return; }
  const ago = j.mtime ? Math.max(0, Math.round((Date.now() / 1000 - j.mtime) / 60)) : null;
  const shown = j.lines.slice().reverse().slice(0, buildOpen ? 12 : 3);
  $("build").innerHTML = `<div class="h">BUILD${ago == null ? "" : ` · last step ${ago ? ago + " min ago" : "just now"}`}</div>`
    + shown.map(l => { const m = l.match(/^(?:\d{4}-\d\d-\d\d[ T])?(\d\d:\d\dZ?):?\s+(.*)$/);
      return `<div class="l">${m ? `<span class="t">${esc(m[1])}</span>${esc(m[2])}` : esc(l)}</div>`; }).join("");
  $("build").classList.add("on");
}
$("topbtn").onclick = () => {
  if (mode === "rec") { goTake(t); goLine(0); } else window.vizierTop();
};
$("build").onclick = () => { buildOpen = !buildOpen; $("build").classList.toggle("open", buildOpen); buildlog(); };

(async () => {
  try { if (window.__TAURI__) CFG = (await window.__TAURI__.core.invoke("config")) || {}; } catch (e) { console.error(e); }
  if (FROM_SERVER) CFG.server = location.origin;
  SERVER = (Q.get("server") || store.get("vizier.server") || DEFAULT()).replace(/\/+$/, "");
  if (CFG.selftest) setTimeout(() => window.vizierSelftest && window.vizierSelftest(), 1500);   // `vizier.exe --selftest` (main.rs)
  if (!FROM_SERVER) setInterval(loaderRetry, 30000);   // the bundled fallback: back to the served page once Ra answers (UTO-14092)
  const st = await restoreLocal();   // the last good queue from IndexedDB is on screen before any network answer
  if (LOCAL) startSync(st);
  const k = LQ.ready ? null : kept("script"), kq = LQ.ready ? null : kept("queue");   // no local queue yet: the last script from a legacy save paints now; the first good read replaces it
  if (k && k.sections) { panel.tscript.data = k; panel.tscript.stale = "last saved"; queueShown = k; drawHdr(k); drawTscript(); }
  if (kq && kq.count) { setMode(); drawQueue(kq); }
  // No service worker: on the laptop's WebView2 the page stopped answering DevTools and keys ~1.5 min after an in-place reload while one was registered (12-06). An old registration is removed.
  try { navigator.serviceWorker && navigator.serviceWorker.getRegistrations().then(rs => rs.forEach(r => r.unregister())).catch(() => {}); } catch {}
  connect(); pollHealth();
  // buildlog / context / scripts / coach feed only the RECORD (rec) mode, which no tab reaches now: 4 idle calls per tick on a lossy link.
  const inRec = f => () => mode === "rec" ? f() : null;
  if (Q.get("tab") === "calls") goTab("calls");   // the phone mirror: /ui/app.html?tab=calls
  every(1000, pollHealth); every(1000, pollCalls); every(2000, watchCallsStart); every(2000, inRec(coach)); every(2000, inRec(scripts)); every(5000, inRec(buildlog)); every(5000, inRec(context));
})();

// Bottom mode bar interaction
(() => {
  document.querySelectorAll("#modebar .mode-pill").forEach(p => {
    p.onclick = () => { goTab(p.dataset.mode); };
  });
})();

// Window controls (click only), in a browser's order: minimize, maximize/restore, close (UTO-13626: no keyboard needed), and the always-on-top toggle (off by default).
(() => {
  const inv = (c, a) => window.__TAURI__ ? window.__TAURI__.core.invoke(c, a || {}) : Promise.resolve();
  const pin = on => { const b = document.getElementById("wpin"); b.classList.toggle("on", !!on); b.title = "always on top: " + (on ? "ON (Eagle Live stays above other windows)" : "off"); };
  document.getElementById("wmin").onclick = () => inv("win_ctl", { action: "minimize" }).catch(() => {});
  document.getElementById("wmax").onclick = () => inv("win_ctl", { action: "maximize" }).catch(() => {});
  document.getElementById("wclose").onclick = () => inv("win_ctl", { action: "close" }).catch(() => {});
  document.getElementById("wpin").onclick = () => inv("win_ctl", { action: "pin" }).then(pin).catch(() => {});
  inv("win_ctl", { action: "pinstate" }).then(pin).catch(() => {});
})();
