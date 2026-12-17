/* Pocket Idea OS — planner frontend (vanilla JS, no build step) */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const state = { q: "", filter: "all", ideas: [], counts: {} };
let searchTimer = null;
let refreshTimer = null;
let editingId = null;
let deletingId = null; // id awaiting confirm

// ---------------------------------------------------------------- helpers
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-JSON error body */ }
  if (!res.ok) {
    const msg = (data && (data.error || (data.detail && data.detail.error))) ||
                `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function fmtTime(iso) {
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    });
  } catch (_) { return iso; }
}

function banner(msg, isError = false) {
  const el = $("#status");
  if (!msg) { el.classList.add("hidden"); return; }
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.remove("hidden");
}

// ---------------------------------------------------------------- loading
async function load({ silent = false } = {}) {
  const params = new URLSearchParams({ filter: state.filter, q: state.q });
  try {
    const data = await api(`/api/ideas?${params}`);
    state.ideas = data.ideas;
    state.counts = data.counts || {};
    render();
    $("#healthDot").className = "dot ok";
    if (!silent) banner("");
  } catch (e) {
    $("#healthDot").className = "dot bad";
    if (!silent) banner(`Server unreachable: ${e.message}`, true);
  }
}

async function checkHealth() {
  try {
    const h = await api("/health");
    $("#healthDot").className = h.ok ? "dot ok" : "dot bad";
  } catch (_) {
    $("#healthDot").className = "dot bad";
  }
}

// ---------------------------------------------------------------- rendering
function render() {
  const wrap = $("#cards");
  const tpl = $("#cardTpl");
  wrap.innerHTML = "";

  const c = state.counts;
  $("#meta").textContent = state.ideas.length
    ? `${state.ideas.length} idea${state.ideas.length === 1 ? "" : "s"}` +
      (c && c.unprocessed ? ` · ${c.unprocessed} unprocessed` : "")
    : "";

  $("#empty").classList.toggle("hidden", state.ideas.length > 0);

  for (const idea of state.ideas) {
    const node = tpl.content.cloneNode(true);
    const card = $(".card", node);
    card.dataset.id = idea.id;

    $("[data-role=title]", node).textContent = idea.title;

    const tr = $("[data-role=transcript]", node);
    if (idea.transcript) {
      tr.textContent = idea.transcript;
    } else {
      tr.textContent = idea.processed
        ? "No speech detected in this recording."
        : "Transcribing… (use ↻ STT to retry)";
      tr.classList.add("empty");
      if (!idea.processed) tr.classList.add("pending");
    }

    const tags = $("[data-role=tags]", node);
    for (const t of idea.tags || []) {
      const s = document.createElement("span");
      s.textContent = t;
      tags.appendChild(s);
    }

    const badge = $("[data-role=badge]", node);
    if (idea.status === "archived") { badge.classList.remove("hidden"); }
    if (!idea.processed && idea.status !== "archived") {
      badge.textContent = "unprocessed";
      badge.classList.remove("hidden");
    }

    $("[data-role=time]", node).textContent =
      `${fmtTime(idea.created_at)}${idea.duration_ms ? " · " + (idea.duration_ms / 1000).toFixed(1) + "s" : ""}`;

    // retry STT only when we have audio but no transcript
    if (!idea.processed && idea.audio_file) {
      $$(".act-retry", node).forEach(b => b.classList.remove("hidden"));
    }

    $("[data-role=time]", node).dateTime = idea.created_at;
    wrap.appendChild(node);
  }
}

// ---------------------------------------------------------------- card actions
$("#cards").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button");
  const card = ev.target.closest(".card");
  if (!card) return;
  const id = Number(card.dataset.id);
  const idea = state.ideas.find(i => i.id === id);
  if (!idea) return;

  // title click = edit shortcut
  if (!btn && ev.target.matches(".title")) { openEditor(card, idea); return; }
  if (!btn) return;

  try {
    if (btn.classList.contains("act-edit")) {
      openEditor(card, idea);

    } else if (btn.classList.contains("act-cancel")) {
      closeEditor(card);

    } else if (btn.classList.contains("act-save")) {
      const title = $(".e-title", card).value.trim();
      const transcript = $(".e-transcript", card).value;
      const tags = $(".e-tags", card).value.split(",").map(s => s.trim()).filter(Boolean);
      if (!title) { banner("Title cannot be empty.", true); return; }
      await api(`/api/ideas/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ title, transcript, tags, processed: true }),
      });
      closeEditor(card);
      await load({ silent: true });
      banner("");

    } else if (btn.classList.contains("act-archive")) {
      const to = idea.status === "archived" ? "active" : "archived";
      await api(`/api/ideas/${id}`, { method: "PATCH", body: JSON.stringify({ status: to }) });
      await load({ silent: true });

    } else if (btn.classList.contains("act-retry")) {
      btn.disabled = true; btn.textContent = "…";
      try {
        await api(`/api/ideas/${id}/transcribe`, { method: "POST" });
        await load({ silent: true });
        banner("Transcription complete.");
      } finally { btn.disabled = false; btn.textContent = "↻ STT"; }

    } else if (btn.classList.contains("act-delete")) {
      if (deletingId !== id) {
        deletingId = id;
        btn.textContent = "Confirm?";
        btn.classList.add("confirming");
        setTimeout(() => {
          if (deletingId === id) { btn.textContent = "Delete"; btn.classList.remove("confirming"); deletingId = null; }
        }, 3500);
        return;
      }
      deletingId = null;
      await api(`/api/ideas/${id}`, { method: "DELETE" });
      await load({ silent: true });
      banner("Idea deleted.");
    }
  } catch (e) {
    banner(e.message, true);
  }
});

function openEditor(card, idea) {
  if (editingId && editingId !== idea.id) {
    const prev = $(`.card[data-id="${editingId}"]`);
    if (prev) closeEditor(prev);
  }
  editingId = idea.id;
  $(".card-head", card).classList.add("hidden");
  $(".transcript", card).classList.add("hidden");
  $(".tags", card).classList.add("hidden");
  const ed = $("[data-role=editor]", card);
  ed.classList.remove("hidden");
  $(".e-title", card).value = idea.title;
  $(".e-transcript", card).value = idea.transcript;
  $(".e-tags", card).value = (idea.tags || []).join(", ");
  $(".e-title", card).focus();
}

function closeEditor(card) {
  editingId = null;
  $("[data-role=editor]", card).classList.add("hidden");
  $(".card-head", card).classList.remove("hidden");
  $(".transcript", card).classList.remove("hidden");
  $(".tags", card).classList.remove("hidden");
}

// ---------------------------------------------------------------- controls
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.q = e.target.value.trim(); load({ silent: true }); }, 250);
});

$("#filters").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  state.filter = b.dataset.filter;
  $("#filters button").forEach(x => x.classList.toggle("active", x === b));
  load({ silent: true });
});

document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== $("#search")) {
    e.preventDefault(); $("#search").focus();
  }
  if (e.key === "Escape" && editingId) {
    const card = $(`.card[data-id="${editingId}"]`);
    if (card) closeEditor(card);
  }
});

// ---------------------------------------------------------------- boot
load();
checkHealth();
// Poll: health every 10 s, ideas every 5 s — pause while editing to not lose input.
refreshTimer = setInterval(() => {
  if (!editingId && document.visibilityState === "visible") load({ silent: true });
}, 5000);
setInterval(checkHealth, 10000);
