"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const MODE = { full: "New", "follow-up": "Updated", replies: "Replies", "no-changes": "No changes", draft: "Draft", error: "Error", merged: "Merged" };
const VERDICT = { approve: "Approve", request_changes: "Request changes", waiting_for_author: "Waiting for author", no_changes: "No changes, no blockers" };
const SEV = { critical: ["🔴", "Critical", "sev-c"], important: ["🟠", "Important", "sev-i"], minor: ["🟡", "Minor", "sev-m"] };
const THREAD = { fixed: "fixed", answered: "answered", not_addressed: "not addressed", disputed: "disputed" };

let data = { repos: [] };
let skills = { claude: [], codex: [] }; // per agent: [{name, group, description}] from /api/skills
const choice = new Map(); // "repo:iid" -> {backend, skill: {claude, codex}} picked in a row; survives re-renders
const SKILL_FIELD = { claude: "skill", codex: "codex_skill" }; // repo column with that agent's default
let openReview = null; // review id shown in the side panel
let pollTimer = null;

async function api(method, url, body) {
  const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}

function toast(msg, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), ms);
}

async function guard(fn) {
  try { return await fn(); } catch (e) { toast("Error: " + e.message, 7000); }
}

// ---------- list ----------
async function loadSkills() {
  const r = await api("GET", "/api/skills").catch(() => ({}));
  skills = { claude: r.claude || [], codex: r.codex || [] };
}

// <option>s for a review method of one agent: Built-in, then review-related skills, then the rest by group
function skillOptions(selected, backend) {
  const list = skills[backend] || [];
  const opt = (s, label) => `<option value="${esc(s.name)}" title="${esc(s.description || s.name)}" ${s.name === selected ? "selected" : ""}>${esc(label)}</option>`;
  const short = (n) => n.split(":").pop();
  // "review" in the name, or a description about reviewing code (not e.g. "review access policy")
  const isReview = (s) => /review/i.test(s.name.split(":").pop()) || /code.?review|review(ing)? (a |the |your )?(code|changes|diff|pull|merge|PR|MR)/i.test(s.description);
  let html = `<option value="" ${selected ? "" : "selected"}>Built-in</option>`;
  const rev = list.filter(isReview);
  if (rev.length) html += `<optgroup label="Review skills">${rev.map((s) => opt(s, s.name)).join("")}</optgroup>`;
  const groups = {};
  for (const s of list.filter((s) => !isReview(s))) (groups[s.group] ||= []).push(s);
  for (const [g, list] of Object.entries(groups)) html += `<optgroup label="${esc(g)}">${list.map((s) => opt(s, short(s.name))).join("")}</optgroup>`;
  if (selected && !list.some((s) => s.name === selected)) html += `<option value="${esc(selected)}" selected>${esc(selected)}</option>`;
  return html;
}

async function load() {
  data = await api("GET", "/api/overview");
  for (const r of data.repos) if (!r.refreshing) watched.delete(r.repo.id);
  render();
  schedule();
}

// refreshes shown in the middle of the page until they end: started by a click, or running when the page
// opened or the tab came back. An auto-refresh while the tab stays in view only dims the repo's Refresh button: no box over the list every few minutes
const asked = new Set(); // repo ids, clicked here: end with their request
const watched = new Set(); // repo ids, running on the server: end when the overview says so
function showLoading() {
  const ids = new Set([...asked, ...watched]);
  const repos = (data?.repos || []).filter((r) => ids.has(r.repo.id));
  const done = repos.reduce((n, r) => n + (r.progress?.done || 0), 0), total = repos.reduce((n, r) => n + (r.progress?.total || 0), 0);
  $("#loading").classList.toggle("hidden", !ids.size);
  $("#loadingWhat").textContent = ids.size > 1 ? `${ids.size} repositories` : repos[0]?.repo.name || "";
  $("#loadingCount").textContent = total ? `${done} of ${total} read` : "Getting the list…";
}

function schedule() {
  clearTimeout(pollTimer);
  const busy = data.running > 0 || asked.size > 0 || data.repos.some((r) => r.refreshing);
  pollTimer = setTimeout(async () => {
    await guard(load);
    if (openReview) await guard(() => showReview(openReview, true));
  }, busy ? 2500 : 20000);
}

// the table column is narrow: short labels there, the full one on hover and in the panel
const VERDICT_SHORT = { request_changes: "Changes", waiting_for_author: "Waiting", no_changes: "No changes" };
const VERDICT_CLS = { approve: "b-approved", request_changes: "b-error",
  waiting_for_author: "b-follow-up", no_changes: "b-no-changes" };

function reviewCell(m) {
  const r = m.review;
  if (!r) return '<span class="muted">—</span>';
  if (r.status === "queued") return '<span class="badge b-queued">⏳ queued</span>';
  if (r.status === "running") return `<span class="badge b-running"><span class="spin"></span>reviewing · ${esc(BACKEND_NAME[r.backend] || r.backend)}</span>`;
  if (r.status === "failed") return `<span class="badge b-failed" title="${esc(r.error)}">failed</span>`;
  // Waiting whose threads I resolved since: the server says what the review's own findings make of it
  const v = r.verdict_now || r.result?.verdict;
  const why = r.verdict_now ? `${VERDICT[v] || v}: ${r.verdict_why === "merged" ? "the MR was merged" : "your open threads were resolved"} after this review (it said Waiting for author)`
    : VERDICT[v] || v || "";
  const label = VERDICT_SHORT[v] || VERDICT[v] || v || "done";
  if (r.stale) // the verdict itself shows it: a second word would wrap the cell
    return `<span class="badge outdated" title="${esc(why)}, but new commits were pushed after this review: run it again">↻ ${esc(label)}</span>`;
  return `<span class="badge ${VERDICT_CLS[v] || ""}" title="${esc(why)}">${esc(label)}</span>`;
}

// findings by severity and the button that opens the review panel
// my open threads, still waiting for the author: why a Waiting verdict can come with zero new comments
// my open threads, one compact mark: "↩ N" wait for the author, "✓ N" the review found fixed and wait for me to resolve
function openThreadsMark(m) {
  const open = m.mode === "merged" ? [] : m.open_threads || [];
  const fixed = m.mode === "merged" ? [] : m.fixed_threads || [];
  if (!open.length && !fixed.length) return "";
  const list = (t) => t.map((x) => `<div class="ot-item"><code>${esc(x.where || "general thread")}</code>` +
    `${x.status ? ` · <span class="ot-status">${esc(THREAD[x.status] || x.status)}</span>` : ""}` +
    `<div>${esc(x.first)}</div>${x.last ? `<div class="muted">${esc(x.last)}</div>` : ""}` +
    `${x.comment ? `<div class="muted">AI: ${esc(x.comment)}</div>` : ""}</div>`).join("");
  const pop = (open.length ? `<div class="ot-head">↩ Waiting for the author (${open.length})</div>${list(open)}` : "")
    + (fixed.length ? `<div class="ot-head ot-fixed">✓ Fixed or answered, not resolved yet (${fixed.length}): tick Resolve in the review, then Publish</div>${list(fixed)}` : "");
  const parts = [open.length ? `<span class="ot-open">↩ ${open.length}</span>` : "", fixed.length ? `<span class="ot-done">✓ ${fixed.length}</span>` : ""];
  return `<span class="open-threads" tabindex="0" data-pop="${esc(pop)}">${parts.filter(Boolean).join('<span class="muted"> · </span>')}</span>`;
}

function commentsCell(m) {
  const r = m.review;
  const mark = openThreadsMark(m);
  if (!r || r.status === "queued" || r.status === "running") return mark ? `<div class="cmts">${mark}</div>` : "";
  if (r.status === "failed") return `<a href="#" data-open="${r.id}">details</a>`;
  const c = r.counts || {};
  const n = (c.critical ?? 0) + (c.important ?? 0) + (c.minor ?? 0);
  const posted = r.posted || (r.verdict_url ? 1 : 0); // findings, or just the verdict of a review without any
  const counts = `<span class="counts"><span class="sev-c">🔴 ${c.critical ?? 0}</span><span class="sev-i">🟠 ${c.important ?? 0}</span><span class="sev-m">🟡 ${c.minor ?? 0}</span></span> `; // zeros too: the column always reads the same
  return `<div class="cmts">${counts}<button class="small ${posted ? "posted" : ""}" data-open="${r.id}" title="${posted ? (r.posted ? `Posted to GitLab: ${r.posted} of ${n} comment${n === 1 ? "" : "s"}` : "Verdict posted to GitLab") : `Open the review: ${n} comment${n === 1 ? "" : "s"}, nothing posted yet`}">${posted ? "Posted" : "Open"}</button>${mark}</div>`; // the mark after the button: buttons stay in one line
}

// one floating box for row hovers: a box inside the scrolling table would be cut off at the bottom rows
const hoverPop = document.createElement("div");
hoverPop.className = "hover-pop";
document.body.appendChild(hoverPop);
function showPop(el) {
  hoverPop.innerHTML = el.dataset.pop;  // built from escaped values in openThreadsMark
  hoverPop.style.display = "block";
  const r = el.getBoundingClientRect(), w = hoverPop.offsetWidth, h = hoverPop.offsetHeight;
  hoverPop.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
  hoverPop.style.top = `${r.bottom + 6 + h > innerHeight ? r.top - h - 6 : r.bottom + 6}px`;
}
const hidePop = () => { hoverPop.style.display = "none"; };
document.addEventListener("mouseover", (e) => { const el = e.target.closest?.("[data-pop]"); el ? showPop(el) : hidePop(); });
document.addEventListener("focusin", (e) => { const el = e.target.closest?.("[data-pop]"); el ? showPop(el) : hidePop(); });
document.addEventListener("scroll", hidePop, true);

// collapsed repo cards and project groups, remembered across reloads
const collapsed = new Set(JSON.parse(localStorage.getItem("collapsed") || "[]"));
const saveCollapsed = () => localStorage.setItem("collapsed", JSON.stringify([...collapsed]));

const mergedVisible = (m) => m.mode !== "merged" ||
  (data.merged_days > 0 && Date.now() - new Date(m.merged_at) <= data.merged_days * 86400e3);

// "updated 7 min ago": how fresh the repo's GitLab data is (re-rendered by the regular poll)
function ago(ts) {
  if (!ts) return "";
  const min = Math.floor((Date.now() / 1000 - ts) / 60);
  const text = min < 1 ? "just now" : min < 60 ? `${min} min ago` : min < 1440 ? `${Math.floor(min / 60)} h ago` : `${Math.floor(min / 1440)} d ago`;
  return `<span class="muted updated" title="GitLab last read ${esc(new Date(ts * 1000).toLocaleString())}">updated ${text}</span>`;
}

function repoCard({ repo, mrs, has_token, refreshing, refreshed_at, refresh_error }) {
  refreshing ||= asked.has(repo.id); // clicked, the server has not said so yet
  const key = `repo:${repo.id}`;
  const shown = mrs.filter((m) => mergedVisible(m) && (repo.all_mrs || isMine(m)));
  const open = shown.filter((m) => m.mode !== "merged");
  const mine = open.filter(isMine), others = open.filter((m) => !isMine(m)); // others: only with "all MRs" on
  const todo = mine.filter((m) => ["full", "follow-up", "replies"].includes(m.mode) && !m.draft).length;
  const running = open.filter((m) => m.review && ["queued", "running"].includes(m.review.status)).length;
  const summary = [`${mine.length} open`, todo && `${todo} to review`, running && `${running} reviewing`, others.length && `${others.length} other${others.length > 1 ? "s" : ""}`]
    .filter(Boolean).join(" · ");
  return `<section class="repo ${collapsed.has(key) ? "collapsed" : ""}">
    <div class="repo-head" data-collapse="${key}">
      <span class="chev">▾</span>
      <div class="repo-title"><b>${esc(repo.name)}</b> <span class="muted">${esc(repo.path)}</span></div>
      <span class="muted">${summary}</span>
      ${has_token ? "" : '<span class="badge b-error">no token</span>'}
      ${ago(refreshed_at)}
      ${refresh_error ? `<span class="badge b-error" title="${esc(refresh_error)}">auto-refresh failed</span>` : ""}
      <span class="grow"></span>
      <label class="only-mine" title="On: only MRs where you are a reviewer. Off: every open MR of the project, the others in their own section"><input type="checkbox" data-repo-list="${repo.id}" ${repo.all_mrs ? "" : "checked"} ${refreshing ? "disabled" : ""}> Only my reviews</label>
      ${repoDefaults(repo)}
      <button class="small" data-refresh="${repo.id}" ${refreshing ? 'disabled title="Reading GitLab…"' : ""}>Refresh</button>
      <button class="small" data-pending="${repo.id}" title="Review every MR here that has no up-to-date review${others.length ? " (only where you are a reviewer)" : ""}">Review all</button>
      <button class="small icon" data-edit="${repo.id}" title="Repository settings" aria-label="Repository settings">⚙</button>
    </div>
    <div class="repo-body">
    ${shown.length ? `<div class="scroll"><table class="mrs">
      <colgroup><col><col class="c-author"><col class="c-date"><col class="c-status"><col class="c-flags"><col class="c-appr"><col class="c-verdict"><col class="c-comments"><col class="c-actions"></colgroup>
      <tr><th>Merge request</th><th>Author</th><th title="Created; for a merged MR, the day it was merged">Date</th><th>Status</th><th class="flags" title="Merge conflicts or a needed rebase, and the pipeline of the current commit">Checks</th><th>Approved</th><th>AI Verdict</th><th>AI Comments</th><th></th></tr>
      ${tableRows(repo, mine, others, shown.filter((m) => m.mode === "merged"))}
    </table></div>` : `<p class="muted" style="padding:0 14px">No ${repo.all_mrs ? "open MRs" : "MRs where you are a reviewer"} (or the list has not been refreshed yet).</p>`}
    </div>
  </section>`;
}

function render() {
  showLoading();
  const parts = [];
  if (!data.backends.length) parts.push("⚠ neither claude nor codex CLI found");
  if (data.running) parts.push(`agents running: ${data.running}`);
  if (data.queued) parts.push(`queued: ${data.queued}`);
  $("#runinfo").textContent = parts.join(" · ");
  $("#empty").classList.toggle("hidden", data.repos.length > 0);
  const groups = new Map();
  for (const r of data.repos) {
    const p = r.repo.project || "";
    if (!groups.has(p)) groups.set(p, []);
    groups.get(p).push(r);
  }
  const named = [...groups.keys()].some(Boolean);
  const scrolled = new Map([...document.querySelectorAll(".mr-title")].filter((t) => t.scrollLeft).map((t) => [t.dataset.mr, t.scrollLeft]));
  $("#repos").innerHTML = [...groups].map(([project, repos]) => {
    const key = `project:${project}`;
    const head = named ? `<h2 class="project" data-collapse="${esc(key)}"><span class="chev">▾</span>${esc(project || "No project")}
      <span class="muted">${repos.length} repo${repos.length > 1 ? "s" : ""}</span></h2>` : "";
    return `<div class="group ${collapsed.has(key) ? "collapsed" : ""}">${head}<div class="group-body">${repos.map(repoCard).join("")}</div></div>`;
  }).join("");
  for (const t of document.querySelectorAll(".mr-title")) if (scrolled.has(t.dataset.mr)) t.scrollLeft = scrolled.get(t.dataset.mr); // polls re-render every few seconds
  markLongTitles();
}

// titles that don't fit fade out on the right while there is more to scroll to
function markLongTitles() {
  for (const t of document.querySelectorAll(".mr-title"))
    t.classList.toggle("more", t.scrollLeft + t.clientWidth < t.scrollWidth - 1);
}
window.addEventListener("resize", markLongTitles);
document.addEventListener("scroll", (e) => { if (e.target.classList?.contains("mr-title")) markLongTitles(); }, true);

const isMine = (m) => m.reviewer !== false; // rows stored before this mark existed: only my reviews were listed then

// my open MRs (as GitLab listed them), then two sections that fold: those where I'm not a reviewer, and merged ones,
// newest merge first
function tableRows(repo, mine, others, merged) {
  const rows = (mrs) => mrs.map((m) => row(repo, m)).join("");
  const section = (id, title, mrs) => {
    if (!mrs.length) return "";
    const key = `${id}:${repo.id}`, folded = collapsed.has(key);
    return `<tr class="section ${folded ? "folded" : ""}" data-collapse="${key}"><td colspan="9"><span class="chev">▾</span> ${title} <span class="muted">(${mrs.length})</span></td></tr>`
      + (folded ? "" : rows(mrs));
  };
  return rows(mine) + section("others", "Not a reviewer", others)
    + section("merged", "Merged", [...merged].sort((a, b) => b.merged_at.localeCompare(a.merged_at)));
}

const day = (iso) => iso ? `<span class="muted" title="${esc(new Date(iso).toLocaleString())}">${esc(new Date(iso).toLocaleDateString())}</span>` : '<span class="muted">—</span>';

// one Date column: created, or for a merged MR the day it was merged (both on hover)
const plainDay = (iso) => iso ? new Date(iso).toLocaleDateString() : "—";
const mergedDay = (m) => `<span class="muted" title="Created ${esc(plainDay(m.created_at))} · merged ${esc(plainDay(m.merged_at))}">${esc(plainDay(m.merged_at))}</span>`;

// Approved column: who approved, and (for open MRs) the approve / unapprove toggle itself
function approvedCell(repo, m) {
  const by = m.approved_by || [];
  const others = Math.max(0, by.length - (m.approved_by_me ? 1 : 0));
  const who = by.length ? `Approved by ${by.join(", ")}` : "No approvals yet";
  const othersChip = others ? `<span class="badge" title="${esc(who)}">✔ ${others}</span>` : "";
  if (m.mode === "merged")
    return m.approved_by_me ? `<span class="badge b-approved" title="${esc(who)}">✔ you${others ? ` +${others}` : ""}</span>`
      : othersChip || '<span class="muted">—</span>';
  const key = `${repo.id}:${m.iid}`;
  if (m.approved_by_me)
    return `<button class="small appr on" data-unapprove="${key}" title="${esc(who)}. Click to remove your approval">✔ you${others ? ` +${others}` : ""}</button>`;
  return `<button class="small appr" data-approve="${key}" ${m.draft ? 'data-draft="1"' : ""} title="${esc(who)}">Approve</button> ${othersChip}`;
}

const MERGE_STATUS = { conflict: "Merge conflicts", need_rebase: "Needs a rebase", mergeable: "Can be merged",
  ci_must_pass: "CI must pass", ci_still_running: "CI is running", discussions_not_resolved: "Unresolved threads",
  not_approved: "Not approved yet", draft_status: "Draft", blocked_status: "Blocked by another MR", checking: "GitLab is checking" };
// GitLab hasn't re-checked the MR yet: the server keeps the last known conflict answer meanwhile
const RECHECKING = ["unchecked", "checking", "cannot_be_merged_recheck", "cannot_be_merged_rechecking"];
// not finished yet: running (a circle two thirds filled, as of the last refresh) or waiting to start (empty circle)
const CI_WAITING = ["created", "waiting_for_resource", "preparing", "pending", "scheduled"];
// grey: the pipeline stopped without a result (manual: waits for someone to start a job)
const CI_STOPPED = ["canceled", "canceling", "skipped", "manual"];
// CI icons as GitLab draws them: a circle with a mark inside (all one size, stroke in the current color)
const CI_MARK = {
  ok: '<path d="M5 8.3l2 2L11 6" fill="none"/>',
  failed: '<path d="M5.7 5.7l4.6 4.6M10.3 5.7l-4.6 4.6" fill="none"/>',
  running: '<path d="M8 8V3.5A4.5 4.5 0 1 1 4.1 10.25Z" stroke="none" fill="currentColor"/>',  // two thirds filled
  waiting: "",
  stopped: '<path d="M5 11L11 5" fill="none"/>',
};
const ciIcon = (kind) => `<svg class="ci-icon" viewBox="0 0 16 16" aria-hidden="true" stroke="currentColor" stroke-width="1.6"
  stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="7" fill="none"/>${CI_MARK[kind]}</svg>`;
// merge then CI, side by side; no CI symbol: no pipeline for the current commit
function flagsCell(m) {
  if (m.mode === "merged") return "";
  const tip = MERGE_STATUS[m.merge_status] || m.merge_status;
  const rechecking = RECHECKING.includes(m.merge_check) || RECHECKING.includes(m.merge_status);
  const merge = m.has_conflicts
    ? `<span class="mark-conflict" title="${rechecking ? "Merge conflicts, as last seen: GitLab is re-checking" : "Merge conflicts"}">⚠</span>`
    : m.merge_status === "need_rebase" ? `<span class="mark-rebase" title="${esc(tip)}">↻</span>` : "";
  const p = m.pipeline;
  const ciLink = (cls, sym, title) => p.url ? `<a class="${cls}" href="${esc(p.url)}" target="_blank" title="${title}">${sym}</a>`
    : `<span class="${cls}" title="${title}">${sym}</span>`;
  const said = p && `Pipeline: ${esc(String(p.status).replaceAll("_", " "))}`;
  const kind = !p ? "" : p.status === "success" ? "ok" : p.status === "failed" ? "failed" : p.status === "running" ? "running"
    : CI_WAITING.includes(p.status) ? "waiting" : CI_STOPPED.includes(p.status) ? "stopped" : "";
  const ci = kind ? ciLink(`mark-ci mark-ci-${kind}`, ciIcon(kind), said) : "";
  return [merge, ci].filter(Boolean).join(" ");
}

// hover on a title: the title, the size of the MR (not known for drafts and merged ones), how the description starts
function titleHint(m) {
  const st = m.diff_stats;
  const size = st && `${st.files} file${st.files === 1 ? "" : "s"} · +${st.additions} −${st.deletions}`;
  return [[m.title, size].filter(Boolean).join("\n"), m.description_preview].filter(Boolean).join("\n\n");
}

function row(repo, m) {
  const running = m.review && ["queued", "running"].includes(m.review.status);
  const canReview = m.mode !== "error";
  const merged = m.mode === "merged";
  const err = m.mode === "error" ? ` title="${esc(m.error)}"` : "";
  return `<tr class="${m.draft ? "draft" : ""} ${merged ? "merged" : ""}">
    <td class="mr" title="${esc(titleHint(m))}"><div class="mr-title" data-mr="${repo.id}:${m.iid}"><a href="${esc(m.url)}" target="_blank">!${m.iid}</a> ${esc(m.title)}</div></td>
    <td>${esc(m.author)}</td>
    <td>${merged ? mergedDay(m) : day(m.created_at)}</td>
    <td><span class="badge b-${m.mode}"${err}>${MODE[m.mode] || m.mode}</span></td>
    <td class="flags">${flagsCell(m)}</td>
    <td>${approvedCell(repo, m)}</td>
    <td>${reviewCell(m)}</td>
    <td class="comments">${commentsCell(m)}</td>
    <td class="actions">${merged ? "" : `<div class="act">${running ? `<button class="small" data-cancel="${m.review.id}">Stop</button>` :
        `${backendSelect(repo, m)}${skillSelect(repo, m)}<button class="small primary" data-review="${repo.id}:${m.iid}" ${canReview && data.backends.length ? "" : "disabled"}>Review</button>`}</div>`}
    </td></tr>`;
}

const BACKEND_NAME = { claude: "Claude", codex: "Codex" };
// agent a row will run: picked in the row, else the repo default, else the first installed
function rowBackend(repo, iid) {
  const avail = data.backends || [];
  const picked = choice.get(`${repo.id}:${iid}`)?.backend;
  return avail.includes(picked) ? picked : avail.includes(repo.backend) ? repo.backend : avail[0];
}

function backendSelect(repo, m) {
  const avail = data.backends || [];
  if (avail.length === 0) return '<span class="badge b-error" title="Install the claude or codex CLI">no agent</span>';
  if (avail.length === 1) return `<span class="muted">${BACKEND_NAME[avail[0]]}</span>`;
  const def = rowBackend(repo, m.iid);
  return `<select class="small" data-backend="${repo.id}:${m.iid}">${avail.map((b) =>
    `<option value="${b}" ${b === def ? "selected" : ""}>${BACKEND_NAME[b]}</option>`).join("")}</select>`;
}

// the repo's default agent and method, saved at once; rows without their own pick follow it
function repoDefaults(repo) {
  const avail = data.backends || [];
  if (!avail.length) return "";
  const backend = avail.includes(repo.backend) ? repo.backend : avail[0];
  const agent = avail.length > 1
    ? `<select class="small" data-repo-backend="${repo.id}" title="Default agent for this repository">${avail.map((b) =>
        `<option value="${b}" ${b === backend ? "selected" : ""}>${BACKEND_NAME[b]}</option>`).join("")}</select>`
    : `<span class="muted" title="The only agent installed">${BACKEND_NAME[backend]}</span>`; // as in the MR rows
  const method = `<select class="small skill" data-repo-skill="${repo.id}" data-for="${backend}" title="Default review method for ${BACKEND_NAME[backend]} in this repository">${skillOptions(repo[SKILL_FIELD[backend]] || "", backend)}</select>`;
  return `<span class="repo-defaults" title="Defaults for new reviews"><span class="muted">Default:</span>${agent}${method}</span>`;
}

document.addEventListener("change", (e) => {
  const s = e.target.closest("[data-repo-backend],[data-repo-skill]");
  if (!s) return;
  const id = s.dataset.repoBackend || s.dataset.repoSkill;
  const body = s.dataset.repoBackend ? { backend: s.value } : { [SKILL_FIELD[s.dataset.for]]: s.value };
  guard(async () => { await api("PATCH", `/api/repos/${id}/defaults`, body); await load(); });
});

// which MRs are listed. Only mine: the others are hidden, no need to ask GitLab (the next refresh drops them).
// All: a quick refresh, so only the added MRs are read in full
async function refreshRepo(id, quick = false) {
  id = +id;
  asked.add(id);
  showLoading();
  const reading = api("POST", `/api/repos/${id}/refresh?quick=${quick}`);
  load().catch(() => {}); // the header shows it too, and the fast poll starts
  try { await reading; } catch (err) { toast("Refresh: " + err.message, 7000); }
  asked.delete(id);
  showLoading();
  await guard(load);
}
document.addEventListener("change", (e) => {
  const s = e.target.closest("[data-repo-list]");
  if (!s) return;
  const id = s.dataset.repoList, all_mrs = !s.checked;
  guard(async () => { await api("PATCH", `/api/repos/${id}/defaults`, { all_mrs }); if (all_mrs) refreshRepo(id, true); else await load(); });
});

// the method list belongs to the row's agent: switching Claude/Codex swaps it
function skillSelect(repo, m) {
  const key = `${repo.id}:${m.iid}`, backend = rowBackend(repo, m.iid);
  if (!backend) return "";
  const sel = choice.get(key)?.skill?.[backend] ?? (repo[SKILL_FIELD[backend]] || "");
  return `<select class="small skill" data-skill="${key}" title="Review method for ${BACKEND_NAME[backend]}: Built-in or one of its skills (default from the repo settings)">${skillOptions(sel, backend)}</select>`;
}

document.addEventListener("change", (e) => {
  const s = e.target.closest("[data-backend],[data-skill]");
  if (!s) return;
  const key = s.dataset.backend || s.dataset.skill;
  const [repoId, iid] = key.split(":");
  const repo = data.repos.find((r) => r.repo.id == repoId)?.repo;
  if (!repo) return;
  const cur = choice.get(key) || {};
  if (s.dataset.backend) {
    choice.set(key, { ...cur, backend: s.value });
    const old = $(`[data-skill="${key}"]`);
    if (old) old.outerHTML = skillSelect(repo, { iid }); // this agent's skills and its own default
  } else {
    choice.set(key, { ...cur, skill: { ...cur.skill, [rowBackend(repo, iid)]: s.value } });
  }
});

document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-collapse]");
  if (c && !e.target.closest("button,a,select,label")) {
    const k = c.dataset.collapse;
    collapsed.has(k) ? collapsed.delete(k) : collapsed.add(k);
    saveCollapsed();
    return render();
  }
  const t = e.target.closest("[data-refresh],[data-pending],[data-edit],[data-review],[data-approve],[data-unapprove],[data-open],[data-cancel]");
  if (!t) return;
  e.preventDefault();
  const d = t.dataset;
  if (d.refresh) return refreshRepo(d.refresh);
  if (d.pending) return reviewPending(+d.pending);
  if (d.edit) return openRepoDialog(data.repos.find((r) => r.repo.id == d.edit).repo);
  if (d.open) return guard(() => showReview(+d.open));
  if (d.cancel) return guard(async () => { await api("POST", `/api/reviews/${d.cancel}/cancel`); await load(); });
  if (d.review) {
    const [repo, iid] = d.review.split(":");
    const backend = $(`[data-backend="${d.review}"]`)?.value || null;
    const skill = $(`[data-skill="${d.review}"]`)?.value ?? null;
    const mr = data.repos.flatMap((r) => r.mrs.map((m) => [r.repo.id, m])).find(([r, m]) => r == repo && m.iid == iid)?.[1];
    if (mr?.draft && !confirm(`!${iid} is a Draft. Review it anyway?`)) return;
    return guard(async () => { await api("POST", `/api/repos/${repo}/mrs/${iid}/review`, { backend, skill }); await load(); });
  }
  if (d.approve || d.unapprove) {
    const [repo, iid] = (d.approve || d.unapprove).split(":");
    const undo = !!d.unapprove;
    const q = undo ? `Remove your approval from !${iid} in GitLab?`
      : d.draft ? `!${iid} is a Draft: the author may still be working on it. Approve it in GitLab anyway?`
      : `Approve !${iid} in GitLab?`;
    if (!confirm(q)) return;
    return guard(async () => { await api("POST", `/api/repos/${repo}/mrs/${iid}/approve?undo=${undo}`); toast(undo ? "Approval removed" : "Approved"); await load(); });
  }
});

// auto-refresh: only while this tab is visible. The server decides which repos are due (their own interval) and
// refreshes them in the background, so several open tabs don't multiply GitLab calls.
async function autoRefresh(show = false) {
  if (document.visibilityState !== "visible" || !data?.auto_refresh_min) return;
  const { started } = await api("POST", "/api/refresh-auto").catch(() => ({ started: [] }));
  if (show) started.forEach((id) => watched.add(id));
  if (started.length) load().catch(() => {}); // dims Refresh; the fast poll picks up the result
}
setInterval(() => autoRefresh(), 60000);
// the page opened, or back to the tab: catch up at once, and show whatever is being read
async function arrive() {
  await guard(load);
  for (const r of data?.repos || []) if (r.refreshing) watched.add(r.repo.id);
  showLoading();
  await autoRefresh(true);
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") arrive(); });

$("#refreshAll").onclick = () => { for (const r of data.repos) if (r.has_token && !r.refreshing && !asked.has(r.repo.id)) refreshRepo(r.repo.id); };

// MRs that need a review (new, updated, replies) and have no fresh one; one repo or all of them
const reviewPending = (repoId = null) => guard(async () => {
  const todo = [];
  for (const { repo, mrs } of data.repos.filter((r) => repoId == null || r.repo.id == repoId))
    for (const m of mrs) {
      const fresh = m.review && m.review.status !== "failed" && !m.review.stale;
      // drafts only by hand: after a manual review a draft's stored mode can be "full" too, so check the flag
      // and where I'm not a reviewer too: "Review all" must not start agents on a whole project
      if (isMine(m) && ["full", "follow-up", "replies"].includes(m.mode) && !m.draft && !fresh) todo.push([repo.id, m.iid]);
    }
  if (!todo.length) return toast("Nothing to review: everything is up to date");
  if (!confirm(`Start reviews for ${todo.length} MR(s)? Up to ${data.concurrency} run in parallel, the rest are queued.`)) return;
  for (const [repo, iid] of todo) await api("POST", `/api/repos/${repo}/mrs/${iid}/review`, {});
  await load();
});
$("#reviewPending").onclick = () => reviewPending();

// ---------- settings for all repositories ----------
const SETTINGS = { concurrency: "#concurrency", merged_days: "#mergedDays", auto_refresh_min: "#autoRefresh",
  review_rules: "#rulesText", signature: "#signatureText", verdict_with_lines: "#verdictWithLines" };
const TABS = [...document.querySelectorAll("#settingsDialog [role=tab]")];
let opened = {}; // the fields as the dialog opened: only what was changed is saved
const settingValue = (el) => (el.type === "checkbox" ? el.checked : el.matches("select") ? +el.value : el.value);
const settingValues = () => Object.fromEntries(Object.entries(SETTINGS).map(([k, sel]) => [k, settingValue($(sel))]));
function showTab(tab) {
  for (const t of TABS) {
    t.setAttribute("aria-selected", t === tab);
    t.tabIndex = t === tab ? 0 : -1;
    $("#" + t.getAttribute("aria-controls")).classList.toggle("hidden", t !== tab);
  }
}
TABS.forEach((t, i) => {
  t.onclick = () => showTab(t);
  t.onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const next = TABS[(i + step + TABS.length) % TABS.length];
    showTab(next);
    next.focus();
  };
});
$("#openSettings").onclick = () => guard(async () => {
  $("#builtInRules").textContent = (await api("GET", "/api/built-in-rules")).text;
  for (const [k, sel] of Object.entries(SETTINGS))
    if ($(sel).type === "checkbox") $(sel).checked = !!data[k]; else $(sel).value = data[k] ?? "";
  opened = settingValues();
  showTab(TABS[0]);
  $("#settingsDialog").showModal();
});
$("#cancelSettings").onclick = () => $("#settingsDialog").close();
$("#saveSettings").onclick = () => guard(async () => {
  const patch = Object.fromEntries(Object.entries(settingValues()).filter(([k, v]) => v !== opened[k]));
  if (Object.keys(patch).length) await api("PATCH", "/api/settings", patch);
  $("#settingsDialog").close();
  if (!Object.keys(patch).length) return;
  toast("review_rules" in patch ? "Saved: the rules apply to new reviews" : "Saved");
  await load();
  updateSelCount(); // an open review panel: does the verdict go with line comments
  if ("auto_refresh_min" in patch) autoRefresh(true);
});

// ---------- repo dialog ----------
let editingRepo = null;
function openRepoDialog(repo) {
  editingRepo = repo || null;
  const f = $("#repoForm");
  f.reset();
  $("#repoDialogTitle").textContent = repo ? `Repository: ${repo.name}` : "New repository";
  if (repo) for (const k of ["name", "project", "base_url", "path", "git_url", "backend", "instructions", "jira_url", "jira_email", "jira_keys"]) f.elements[k].value = repo[k] || "";
  f.elements.reviewer_only.checked = !repo?.all_mrs;
  const hasJira = repo && data.repos.find((r) => r.repo.id === repo.id)?.has_jira_token;
  f.elements.jira_token.placeholder = hasJira ? "saved: leave empty to keep it" : repo?.jira_url ? "not set yet" : "";
  const fillSkills = () => {
    for (const [backend, field] of Object.entries(SKILL_FIELD)) {
      const box = $(`[data-skill-field="${backend}"]`);
      box.classList.toggle("hidden", !(data.backends || []).includes(backend)); // agent not installed
      $("[data-skill-select]", box).innerHTML = skillOptions(repo?.[field] || "", backend) + '<option value="__custom">Other (type a name)…</option>';
      syncSkillField(box);
    }
  };
  fillSkills();
  loadSkills().then(fillSkills); // pick up skills installed since the page loaded
  $("#deleteRepo").classList.toggle("hidden", !repo);
  $("#repoDialog").showModal();
}
function syncSkillField(box) {
  const backend = box.dataset.skillField, sel = $("[data-skill-select]", box), custom = sel.value === "__custom";
  $("[data-skill-custom]", box).classList.toggle("hidden", !custom);
  const s = (skills[backend] || []).find((x) => x.name === sel.value);
  $("[data-skill-hint]", box).textContent = custom ? `Any skill name ${BACKEND_NAME[backend]} can call.` :
    s ? (s.description || s.name) : sel.value ? "Typed by hand: not among the installed skills." : "Review Desk's own method.";
}
for (const box of document.querySelectorAll("[data-skill-field]")) $("[data-skill-select]", box).onchange = () => syncSkillField(box);
$("#addRepo").onclick = () => openRepoDialog(null);
$("#cancelRepo").onclick = () => $("#repoDialog").close();
$("#repoForm").onsubmit = (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  delete body.reviewer_only;
  body.all_mrs = !e.target.elements.reviewer_only.checked;
  if (!body.token) delete body.token;
  if (!body.jira_token) delete body.jira_token;
  for (const field of Object.values(SKILL_FIELD)) {
    if (body[field] === "__custom") body[field] = (body[`${field}_custom`] || "").trim();
    delete body[`${field}_custom`];
  }
  guard(async () => {
    if (editingRepo) {
      await api("PUT", `/api/repos/${editingRepo.id}`, body);
      if (body.all_mrs && !editingRepo.all_mrs) refreshRepo(editingRepo.id, true); // as the header switch
    } else refreshRepo((await api("POST", "/api/repos", body)).id);
    $("#repoDialog").close();
    await load();
  });
};
$("#deleteRepo").onclick = () => {
  if (!confirm(`Remove ${editingRepo.name} from Review Desk? Its token is deleted from Keychain. Nothing changes in GitLab.`)) return;
  guard(async () => { await api("DELETE", `/api/repos/${editingRepo.id}`); $("#repoDialog").close(); await load(); });
};

// ---------- review panel ----------
let detail = null;
let descOpen = localStorage.getItem("descOpen") !== "0"; // MR description block in the panel
let droppedOpen = false; // "Dropped after verification" list: stays as you left it while you tick findings
document.addEventListener("toggle", (e) => {
  if (e.target.matches?.("details[data-desc]")) localStorage.setItem("descOpen", (descOpen = e.target.open) ? "1" : "0");
  if (e.target.matches?.("details[data-dropped]")) droppedOpen = e.target.open; // survives the panel's re-renders
}, true);

async function showReview(id, quiet = false) {
  const scroll = $("#detailBody").scrollTop;
  if (quiet && document.activeElement?.closest?.("#detail textarea")) return; // don't clobber typing
  detail = await api("GET", `/api/reviews/${id}`);
  if (!quiet && (detail.review.verdict_url || detail.findings.some((f) => f.posted_url))) {
    // comments deleted in GitLab (the verdict's too) lose their "posted" mark, so they can go out again (either mode)
    const sync = await api("POST", `/api/reviews/${id}/sync-posted`).catch(() => null);
    if (sync?.reset) { // comments deleted in GitLab: the cards show it, and the table's Posted mark may go
      detail = await api("GET", `/api/reviews/${id}`);
      load().catch(() => {}); // the next poll retries
    }
  }
  openReview = id;
  const { review: r, mr, findings, threads } = detail;
  $("#detail").classList.remove("hidden");
  $("#detailTitle").innerHTML = `<b><a href="${esc(mr.url)}" target="_blank">!${mr.iid}</a> ${esc(mr.title)}</b>
    <div class="muted">${esc(mr.author)} · ${esc(r.backend)} · ${MODE[r.mode] || r.mode} · ${detail.elapsed}s · <code>${esc(r.head_sha.slice(0, 8))}</code>${methodNote(r.result?.agent_run)}${detail.has_prompt ? ' · <button class="link" data-prompt title="What exactly the agent was told">Prompt</button>' : ""}</div>`;
  const res = r.result || {};
  const desc = (mr.description || "").trim();
  const project = (mr.url || "").split("/-/")[0];
  const st = mr.diff_stats;
  const size = st ? `<p class="diffstat muted">${st.files} file${st.files === 1 ? "" : "s"} changed · <span class="add">+${st.additions}</span> <span class="del">−${st.deletions}</span></p>` : "";
  let html = `<details class="desc" data-desc ${descOpen ? "open" : ""}><summary>MR description</summary>
    ${desc ? `<div class="summary md">${md(desc, project)}</div>` : '<p class="muted">No description.</p>'}</details>${size}`;
  if (r.status === "queued" || r.status === "running") html = `<p>${r.status === "queued" ? "Queued…" : "Agent is working…"}</p>`;
  else if (r.status === "failed") html = `<p class="badge b-failed">failed</p><div class="log">${esc(r.error)}</div><p class="muted">Logs: ${esc(r.run_dir || "")}</p>`;
  else {
    html += `<h3>Verdict: <span class="badge verdict ${VERDICT_CLS[res.verdict] || ""}">${esc(VERDICT[res.verdict] || res.verdict)}</span></h3>`;
    const summary = res.summary ?? res.summary_en ?? res.summary_ru; // older reviews used *_en / *_ru
    if (summary) html += `<div class="summary">${esc(summary)}</div>`;
    if (res.open_threads?.length) html += `<h3>Open threads (waiting for author)</h3><ul class="threads">${res.open_threads.map((t) => `<li>${threadRef(threads[t], t)}</li>`).join("")}</ul>`;
    // each of my still open threads gets its own Resolve tick (fixed / answered start ticked); Publish resolves those
    const offer = Object.fromEntries((detail.resolve || []).map((t) => [t.id, t]));
    const tick = (id) => offer[id] ? `<label class="check resolve-tick" title="Resolve this thread in GitLab on Publish"><input type="checkbox" data-resolve="${esc(id)}" ${offer[id].checked ? "checked" : ""}> Resolve</label>`
      : threads[id]?.resolved ? '<span class="muted resolve-tick">resolved</span>' : "";
    if (res.previous_threads?.length) html += `<h3>My earlier comments</h3><ul class="threads">${res.previous_threads.map((p) =>
      `<li>${tick(p.thread_id)}${threadRef(threads[p.thread_id], p.thread_id)} — <b>${esc(THREAD[p.status] || p.status)}</b> — ${esc(p.comment ?? p.comment_ru)}</li>`).join("")}</ul>`;
    const arch = res.architecture ?? res.architecture_ru;
    if (arch) html += `<h3>🏗 Architecture</h3><div class="summary">${esc(arch)}</div>`;
    html += ticketBlocks(res);
    const live = findings.filter((f) => !f.dropped), dropped = findings.filter((f) => f.dropped);
    html += `<h3>Findings (${live.length})</h3>` + (live.map(findingCard).join("") || '<p class="muted">none</p>');
    if (dropped.length) html += `<details data-dropped ${droppedOpen ? "open" : ""}><summary>⚪ Dropped after verification (${dropped.length}): tick one to bring it back</summary>${dropped.map(findingCard).join("")}</details>`;
  }
  $("#detailBody").innerHTML = html;
  $("#detailBody").scrollTop = scroll;
  // no findings: the verdict and summary alone can still be posted (once)
  // merged: nothing left to discuss, so no publishing; otherwise findings, a verdict or threads to resolve
  $("#publishBar").classList.toggle("hidden", r.status !== "done" || detail.mr.mode === "merged"
    || (!findings.length && !hasVerdict(r) && !resolvable().length));
  updateSelCount();
}

$("#detailTitle").addEventListener("click", (e) => {
  if (!e.target.closest("[data-prompt]")) return;
  guard(async () => {
    $("#promptText").textContent = (await api("GET", `/api/reviews/${openReview}/prompt`)).prompt;
    $("#promptDialog").showModal();
    $("#promptText").scrollTop = 0;
  });
});
$("#closePrompt").onclick = () => $("#promptDialog").close();

// which review method ran: built-in, or the repo's skill (and whether the agent really invoked it)
function methodNote(run) {
  if (!run) return "";
  const tools = Object.entries(run.tools || {}).map(([k, v]) => `${k} ×${v}`).join(", ");
  const tip = esc([run.plugins?.length ? `plugins: ${run.plugins.join(", ")}` : "plugins: none",
    run.skills?.length ? `skills invoked: ${run.skills.join(", ")}` : "", tools ? `tools: ${tools}` : ""].filter(Boolean).join("\n"));
  if (!run.skill) return ` · <span title="${tip}">built-in method</span>`;
  const mark = run.skill_used === true ? "✓" : run.skill_used === false ? '<span class="warn">⚠ not invoked</span>' : "";
  return ` · <span title="${tip}">skill <code>${esc(run.skill)}</code> ${mark}</span>`;
}

// Jira check: per ticket, what the MR does, what it misses and what it adds beyond the ticket
function ticketBlocks(res) {
  const lookup = res.ticket_lookup;
  if (!lookup?.configured) return "";
  const errors = Object.entries(lookup.errors || {}).map(([k, v]) => `<div class="warn">${esc(v)}</div>`).join("");
  if (!lookup.fetched?.length) {
    const why = lookup.found?.length ? `Jira tickets not loaded: ${esc(lookup.found.join(", "))}` : "No Jira ticket found in the branch, title or commits.";
    return `<h3>🎫 Ticket</h3><p class="muted">${why}</p>${errors}`;
  }
  const checks = Object.fromEntries((res.tickets || []).map((t) => [t.key, t]));
  const list = (title, items, cls) => items?.length ? `<div class="tk-list ${cls}"><b>${title}</b><ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>` : "";
  return lookup.fetched.map((t) => {
    const c = checks[t.key];
    return `<h3>🎫 Ticket <a href="${esc(t.url)}" target="_blank">${esc(t.key)}</a> <span class="muted">${esc(t.summary)} · ${esc(t.status)}</span></h3>` +
      (c ? list("✅ Done", c.done, "done") + list("❌ Missing", c.missing, "missing") + list("➕ Beyond the ticket", c.extra, "extra") ||
        '<p class="muted">The agent reported nothing for this ticket.</p>' : '<p class="muted">The agent did not report on this ticket.</p>');
  }).join("") + errors;
}

function threadRef(t, id) {
  if (!t) return `<code>${esc(id.slice(0, 8))}</code>`;
  const where = t.file ? `${t.file}${t.line ? ":" + t.line : ""}` : "general";
  const first = (t.notes[0]?.body || "").slice(0, 90);
  return `<code>${esc(where)}</code> <span class="muted">«${esc(first)}»</span>`;
}

function findingCard(f) {
  const [icon, , cls] = SEV[f.severity] || SEV.minor;
  const loc = f.file ? `<code>${esc(f.file)}${f.line ? ":" + esc(f.line) : ""}${f.side === "old" ? " (old)" : ""}</code>` : '<span class="muted">whole MR</span>';
  return `<div class="finding ${f.selected ? "" : "off"}" data-f="${f.id}">
    <div class="top">
      <input type="checkbox" data-sel ${f.selected ? "checked" : ""} ${f.posted_url ? "disabled" : ""}>
      <select data-sev class="${cls}">${Object.entries(SEV).map(([k, [i, n]]) => `<option value="${k}" ${k === f.severity ? "selected" : ""}>${i} ${n}</option>`).join("")}</select>
      ${loc}
      <span class="grow"></span>
      ${f.posted_url ? `<a class="posted" href="${esc(f.posted_url)}" target="_blank">posted ↗</a>` : ""}
    </div>
    <div><b>${esc(f.title)}</b></div>
    ${f.drop_reason ? `<div class="ru"><i>Why dropped / downgraded: ${esc(f.drop_reason)}</i></div>` : ""}
    <textarea data-body rows="3" ${f.posted_url ? "disabled" : ""}>${esc(f.body_en)}</textarea>
    ${!f.post_error ? "" : f.post_error.includes("deleted in GitLab") ? `<div class="err">${esc(f.post_error)}</div>`
      : `<div class="err">Not posted: ${esc(f.post_error)}. Switch to “One message” and publish again.</div>`}
  </div>`;
}

// how to publish: "inline" = line comments (+ one comment for findings without a line), "single" = one comment
let postMode = localStorage.getItem("postMode") === "single" ? "single" : "inline";

// the verdict + summary open the general comment until they are posted
const hasVerdict = (r) => ["approve", "request_changes"].includes(r.result?.verdict);
// earlier threads of mine, still open, ticked Resolve in the panel: Publish resolves them
const resolvable = () => (detail?.resolve || []).filter((t) => t.checked);

function updateSelCount() {
  $("#postMode").querySelectorAll("[data-post]").forEach((b) => b.classList.toggle("on", b.dataset.post === postMode));
  if (!detail) return;
  const sel = detail.findings.filter((f) => f.selected && !f.posted_url);
  const inl = postMode === "inline" ? sel.filter((f) => f.file && f.line).length : 0;
  const unposted = hasVerdict(detail.review) && !detail.review.verdict_url;
  const verdict = unposted && (postMode === "single" || data.verdict_with_lines);
  const res = resolvable().length;
  $("#previewBtn").disabled = !sel.length && !verdict && !res; // everything is posted already
  if (!sel.length) {
    $("#selCount").textContent = verdict ? "verdict and summary only" : res ? `${res} earlier thread(s) to resolve` 
      : unposted ? "nothing for line comments; “One message” posts the verdict" : "nothing new to post";
    return;
  }
  const v = verdict ? "verdict + " : "";
  $("#selCount").textContent = postMode === "single" ? `selected: ${sel.length}, ${v}all in one comment`
    : `selected: ${sel.length} (${inl} on lines${sel.length - inl ? `, ${v}${sel.length - inl} without a line → one general comment`
      : verdict ? ", verdict → general comment" : ""})`;
}
$("#postMode").onclick = (e) => {
  const b = e.target.closest("[data-post]");
  if (!b) return;
  postMode = b.dataset.post;
  localStorage.setItem("postMode", postMode);
  updateSelCount();
};

async function patchFinding(id, patch) {
  const f = await api("PATCH", `/api/findings/${id}`, patch);
  const i = detail.findings.findIndex((x) => x.id === id);
  detail.findings[i] = f;
  updateSelCount();
  return f;
}

$("#detailBody").addEventListener("change", (e) => {
  const rt = e.target.closest("[data-resolve]");
  if (rt) {
    guard(async () => {
      await api("PUT", `/api/reviews/${openReview}/resolve/${encodeURIComponent(rt.dataset.resolve)}`, { checked: rt.checked });
      const t = (detail.resolve || []).find((x) => x.id === rt.dataset.resolve);
      if (t) t.checked = rt.checked;
      updateSelCount();
    });
    return;
  }
  const card = e.target.closest("[data-f]");
  if (!card) return;
  const id = +card.dataset.f;
  // severity and selection decide the verdict (the server recomputes it): re-read the panel to show it
  if (e.target.matches("[data-sel]")) guard(async () => { await patchFinding(id, { selected: e.target.checked }); card.classList.toggle("off", !e.target.checked); await showReview(openReview, true); load().catch(() => {}); });
  if (e.target.matches("[data-sev]")) guard(async () => { await patchFinding(id, { severity: e.target.value }); await showReview(openReview, true); load().catch(() => {}); });
  if (e.target.matches("[data-body]")) guard(() => patchFinding(id, { body_en: e.target.value }));
});
$("#closeDetail").onclick = () => { $("#detail").classList.add("hidden"); openReview = null; detail = null; };

// ---------- publish ----------
$("#previewBtn").onclick = () => guard(async () => {
  const ta = document.activeElement;
  if (ta?.matches?.("[data-body]")) ta.blur(); // flush the edit in progress
  await new Promise((r) => setTimeout(r, 150));
  const p = await api("GET", `/api/reviews/${openReview}/preview?mode=${postMode}`);
  $("#inlineList").innerHTML = p.inline.length
    ? `<h3>Line comments (${p.inline.length})</h3>` + p.inline.map((i) => `<div class="il"><code>${esc(i.where)}</code><pre>${esc(i.body)}</pre></div>`).join("")
    : postMode === "single" ? "" : '<p class="muted">No line comments.</p>';
  $("#generalBody").value = p.general;
  $("#asThread").checked = p.thread;
  // the threads ticked Resolve in the panel; the list (and why others can't be resolved) shows on hover
  const ticked = p.resolve.filter((t) => t.checked);
  const thr = (t) => `${t.where ? `<code>${esc(t.where)}</code>` : "general thread"}`;
  $("#resolveWrap").classList.toggle("hidden", !p.resolve.length && !p.resolve_skipped.length);
  $("#resolveCount").textContent = ticked.length ? `Resolve: ${ticked.length} thread${ticked.length === 1 ? "" : "s"}` : "Resolve: none";
  $("#resolvePop").innerHTML = (ticked.length ? "<ul>" + ticked.map((t) =>
    `<li>${thr(t)} <b>${esc(THREAD[t.status] || t.status)}</b> <span class="muted">${esc(t.comment)}</span></li>`).join("") + "</ul>" : "")
    + '<div class="muted">Change it with the Resolve ticks under “My earlier comments”.</div>'
    + (p.resolve_skipped.length ? `<div class="muted">Can't be resolved from here:</div><ul>` + p.resolve_skipped.map((t) =>
      `<li class="muted">${thr(t)} — ${esc(t.reason)}</li>`).join("") + "</ul>" : "");
  $("#threadHint").textContent = p.thread ? "on: this comment has an important or critical finding"
    : "off: no important or critical finding in this comment (line comments are threads anyway)";
  $("#publishDialog").showModal();
});
$("#cancelPublish").onclick = () => $("#publishDialog").close();
$("#confirmPublish").onclick = () => guard(async () => {
  $("#confirmPublish").disabled = true;
  try {
    const rep = await api("POST", `/api/reviews/${openReview}/publish`, { mode: postMode, general_body: $("#generalBody").value, as_thread: $("#asThread").checked });
    const bad = rep.inline.filter((i) => i.error).length;
    $("#publishDialog").close();
    const rbad = rep.resolve_errors.length;
    toast(`Posted: ${rep.inline.length - bad} line comment(s)${bad ? `, ${bad} failed` : ""}${rep.general ? ", general comment" : ""}`
      + `${rep.resolved.length ? `; resolved ${rep.resolved.length} thread(s)` : ""}${rbad ? `, ${rbad} could not be resolved` : ""}`, 6000);
    await showReview(openReview);
    await load(); // the table's Posted mark
  } finally { $("#confirmPublish").disabled = false; }
});

// ---------- theme ----------
const darkNow = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
function paintThemeButton() {
  $("#themeToggle").textContent = darkNow() ? "☀" : "☾";
  $("#themeToggle").title = darkNow() ? "Switch to light theme" : "Switch to dark theme";
}
$("#themeToggle").onclick = () => {
  const t = darkNow() ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  localStorage.setItem("theme", t);
  paintThemeButton();
};
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paintThemeButton);
paintThemeButton();

loadSkills().then(arrive);
