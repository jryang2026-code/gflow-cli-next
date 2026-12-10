const fs = await import("node:fs/promises");
const crypto = await import("node:crypto");
const { params, session, session_path: sessionPath } = JSON.parse(await fs.readFile(inputFile, "utf8"));

const ID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const PROJECT = new RegExp(`^/project/(${ID})(?:/|$)`, "i");
const EDITOR = "flow-prompt-box .ProseMirror";
const PERSONALITY = 'textarea[aria-label="角色性格"], textarea.personality-textarea';
const ADD_MEDIA = 'button[aria-label="添加媒体菜单"], button[aria-label="Add media menu"]';
const ACTIVITY = /异常活动|unusual activity/i;

class FlowError extends Error {
  constructor(code, message, status = "error") {
    super(message);
    this.code = code;
    this.status = status;
  }
}

async function writeJson(file, value) {
  const temporary = `${file}.${crypto.randomUUID()}.tmp`;
  try {
    const handle = await fs.open(temporary, "wx", 0o600);
    try {
      await handle.writeFile(JSON.stringify(value) + "\n", "utf8");
      await handle.sync();
    } finally {
      await handle.close();
    }
    await fs.rename(temporary, file);
  } finally {
    await fs.rm(temporary, { force: true });
  }
}

async function wait(page, selector, timeout = 6000) {
  await page.waitForSelector(selector, { state: "visible", timeout });
}

async function click(page, selector, label) {
  await wait(page, selector);
  await page.click(selector, { label });
}

function css(value) {
  return JSON.stringify(value);
}

async function choose(page, selector, pattern, label) {
  const target = await select(page, selector, pattern);
  await click(page, target, label);
}

async function select(page, selector, pattern) {
  const matches = await page.evaluate(({ selector, source, flags }) => {
    const regex = new RegExp(source, flags);
    return [...document.querySelectorAll(selector)].flatMap((node, index) => {
      const text = node.innerText?.trim() ?? "";
      const aria = node.getAttribute("aria-label") ?? "";
      return node.checkVisibility() && (regex.test(text) || regex.test(aria)) ? [index] : [];
    });
  }, { selector, source: pattern.source, flags: pattern.flags });
  if (matches.length !== 1) {
    throw new FlowError("ui_drift", "Expected exactly one visible Flow control.");
  }
  return `css=${selector} >> nth=${matches[0]}`;
}

function exact(text) {
  return new RegExp("^" + text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "$", "i");
}

async function obstruction(page) {
  const url = new URL(await page.url());
  if (url.hostname === "accounts.google.com") return "sign_in";
  if (url.hostname !== "flow.google.com") return null;
  return page.evaluate(() => {
    const shown = (e) => e.checkVisibility() && e.getBoundingClientRect().width > 1;
    const challenge = [...document.querySelectorAll('iframe[src*="recaptcha"][title], iframe[src*="challenge"]')]
      .find(e => shown(e) && /challenge|验证|挑战/i.test(e.title));
    if (challenge) return "captcha";
    const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')].filter(shown);
    if (dialogs.some(e => /accept (?:the )?(?:upload )?terms|agree to (?:the )?terms|接受.{0,12}条款|同意.{0,12}条款|上传.{0,12}条款/i.test(e.innerText))) {
      return "terms";
    }
    if (!document.querySelector("flow-prompt-box") &&
        [...document.querySelectorAll("button,a")].some(e => shown(e) && /^(sign in|log in|登录)$/i.test(e.innerText.trim()))) {
      return "sign_in";
    }
    return null;
  });
}

function projectUrl(projectId) {
  if (!new RegExp(`^${ID}$`, "i").test(projectId)) {
    throw new FlowError("project_id", "A Flow project UUID is required.");
  }
  return `https://flow.google.com/project/${projectId}`;
}

async function assertProject(page, projectId, suffix = "") {
  const url = new URL(await page.url());
  if (url.origin !== "https://flow.google.com" || url.pathname !== `/project/${projectId}${suffix}`) {
    throw new FlowError("wrong_project", "Flow did not open the requested project view.");
  }
}

async function ready(page, projectId, suffix = "", selector = EDITOR) {
  const expected = projectUrl(projectId) + suffix;
  if ((await page.url()).split(/[?#]/, 1)[0] !== expected) {
    await page.goto(expected, { waitUntil: "domcontentloaded" });
  }
  const blocked = await obstruction(page);
  if (blocked) throw new FlowError(blocked, "User action is required in Ego Lite.", "needs_user");
  if (selector === EDITOR) await leaveAgentMode(page);
  await wait(page, selector, 15000);
  await assertProject(page, projectId, suffix);
}

async function entityId(page, projectId, segment) {
  const url = new URL(await page.url());
  const match = url.pathname.match(new RegExp(`^/project/${projectId}/${segment}/(${ID})$`, "i"));
  if (url.origin !== "https://flow.google.com" || !match) {
    throw new FlowError("unverified_id", "Flow did not expose a project-scoped entity ID.");
  }
  return match[1];
}

async function measure(timings, step, action) {
  const start = performance.now();
  try {
    return await action();
  } finally {
    timings[step] = Math.round((performance.now() - start)) / 1000;
  }
}

async function targetPage(task, label) {
  const pages = await task.pages();
  const page = pages.find(page => page.label === label);
  if (!page) throw new FlowError("page_missing", "The cached Ego Page has closed.");
  return page;
}

// Flow's risk-control notice ("unusual activity") surfaces as a snackbar, alert or tile message.
async function activityShown(page) {
  return page.evaluate(source => [...document.querySelectorAll(
    '[role="alert"], [role="status"], flow-snackbar, .mat-mdc-snack-bar-container, flow-grid-tile-container')]
    .some(e => e.checkVisibility() && new RegExp(source, "i").test(e.innerText)), ACTIVITY.source);
}

async function main(execute) {
  let task;
  let page;
  const timings = {};
  const fields = {};
  try {
    const spaceId = params.space_id ? Number(params.space_id) : session.space_id;
    const label = params.page_label ?? session.page_label ?? "p1";
    if (spaceId) {
      const existing = (await listTaskSpaces()).find(entry => entry.id === spaceId);
      if (!existing) {
        throw new FlowError("space_missing", "The cached Ego TaskSpace has closed.");
      }
      if (existing.ownership !== "agent") {
        throw new FlowError("user_control", "Return control of the Ego TaskSpace to the agent.", "needs_user");
      }
      task = await taskSpace(spaceId);
    } else {
      const name = `gflow-next ${crypto.createHash("sha256").update(sessionPath).digest("hex").slice(0, 12)}`;
      const existing = (await listTaskSpaces()).find(entry => entry.name === name);
      if (existing && existing.ownership !== "agent") {
        throw new FlowError("user_control", "Return control of the Ego TaskSpace to the agent.", "needs_user");
      }
      task = await taskSpace(existing?.id ?? name);
    }
    page = await targetPage(task, label).catch(async error => {
      // A closed or replaced tab is recoverable inside the same TaskSpace.
      if (error.code !== "page_missing") throw error;
      return (await task.pages())[0] ?? await task.newPage();
    });
    fields.space_id = task.spaceId;
    fields.page_label = page.label;
    await writeJson(sessionPath, { space_id: task.spaceId, page_label: page.label });
    const blocked = await obstruction(page);
    if (blocked) throw new FlowError(blocked, "User action is required in Ego Lite.", "needs_user");
    const result = await execute({ params, task, page, timings, fields });
    // After finish() the Page labels are gone, so only a live page is inspected.
    if (!result?.closed && await activityShown(page)) fields.abnormal_activity = true;
    console.log(JSON.stringify({ status: "ok", ...fields, ...result, timings_s: timings }));
  } catch (error) {
    const blocked = page ? await obstruction(page).catch(() => null) : null;
    const status = blocked ? "needs_user" : error.status ?? "error";
    if (status === "needs_user" && task) await task.handOff().catch(() => null);
    const code = blocked ?? error.code ?? "ego_action";
    const message = error instanceof FlowError && !blocked ? error.message
      : blocked ? "User action is required in Ego Lite."
      : "Flow did not reach the expected UI state.";
    if (error?.code === "unusual_activity" || (page && await activityShown(page).catch(() => false))) {
      fields.abnormal_activity = true;
    }
    const detail = error instanceof FlowError ? undefined : String(error?.message ?? error).split("\n", 1)[0].slice(0, 240);
    console.log(JSON.stringify({ status, ...fields, code, message, detail, timings_s: timings }));
  }
}

const GRID = "flow-grid-tile-container";
const VIEWPORT = ".cdk-virtual-scrollable, cdk-virtual-scroll-viewport";
const SEARCH = 'input.search-input[aria-label="搜索"], input.search-input[aria-label="Search"]';
const NO_RESULTS = /没有与您的选项相符的结果|No results match/i;
// A large project answers a search without an exact hit with semantically "related" media instead of
// the no-results notice (L1, resident project). Exact matches are still counted by tile label below.
const RELATED_RESULTS = /(?:^|\n)\s*(?:相关结果|Related results)\s*(?:\n|$)/i;
const SEARCH_SETTLED = new RegExp(`${NO_RESULTS.source}|${RELATED_RESULTS.source}`, "i");
const EMPTY_VIEW = /开始创建或拖放媒体|Start creating or drop media/i;
const DOWNLOAD = 'button[aria-label="下载媒体内容"], button[aria-label="Download media"]';
const AGENT = 'button[aria-label="Flow 智能体"], button[aria-label="Flow Agent"]';
const AGENT_PANEL = "flow-agent-panel";
const AGENT_SETTINGS = 'button[aria-label="智能体设置"], button[aria-label="Agent settings"]';
const MEMORY_CARD = "flow-memory-section > flow-project-brief-card";
const MEMORY_TITLE = 'input.card-title:is([aria-label="记忆标题"], [aria-label="Memory title"])';
const MEMORY_DESCRIPTION = "textarea.card-description";
const MEMORY_SWITCH = '[role="switch"][aria-checked]';

function tileSelector(label, tag) {
  return `${GRID}[aria-label=${css(label)}] ${tag}`;
}

// Flow virtualizes the media grid; walk the visible viewport so rows outside it are still read.
async function scrollGrid(page, mode, target = null) {
  const seen = new Map();
  let pending = false;
  for (let step = 0; step < 80; step++) {
    if (step) await page.waitForTimeout(300);
    const state = await page.evaluate(({ grid, viewport, mode, target, step }) => {
      const view = [...document.querySelectorAll(viewport)].filter(e => e.checkVisibility() &&
        /auto|scroll/.test(getComputedStyle(e).overflowY)).sort((a, b) => b.clientHeight - a.clientHeight)[0];
      if (view && step === 0) view.scrollTop = 0;
      if (mode === "find" && document.querySelector(target)) return { found: true };
      const rows = [...document.querySelectorAll(grid)].flatMap(tile => {
        const name = tile.getAttribute("aria-label");
        const kind = tile.querySelector("flow-character-tile") ? "character"
          : tile.querySelector("flow-image-tile img") ? "image" : null;
        const src = tile.querySelector("img")?.getAttribute("src") ?? "";
        return name && kind ? [{ name, kind, key: `${kind}|${name}|${src}` }] : [];
      });
      const pending = document.querySelector("flow-loading-tile, flow-generating-tile") !== null;
      let atEnd = true;
      if (view && view.clientHeight > 1 && view.scrollTop + view.clientHeight < view.scrollHeight - 2) {
        const before = view.scrollTop;
        view.scrollTop = before + Math.max(200, Math.floor(view.clientHeight * 0.8));
        atEnd = view.scrollTop === before;
      }
      return { rows, pending, atEnd };
    }, { grid: GRID, viewport: VIEWPORT, mode, target, step });
    if (state.found) return { found: true };
    state.rows.forEach(row => seen.set(row.key, { name: row.name, kind: row.kind }));
    pending ||= state.pending;
    if (state.atEnd) {
      await page.evaluate(viewport => document.querySelectorAll(viewport).forEach(e => { e.scrollTop = 0; }), VIEWPORT);
      return { rows: [...seen.values()], partial: pending, found: false };
    }
  }
  return { rows: [...seen.values()], partial: true, found: false };
}

async function scanGrid(page) {
  return scrollGrid(page, "scan");
}

async function revealTile(page, selector) {
  if (!(await scrollGrid(page, "find", selector)).found) {
    throw new FlowError("ui_drift", "The requested Flow tile is not in the current grid.");
  }
  // The floating composer covers the bottom of the grid, so centre the tile before clicking it.
  await page.evaluate(selector => document.querySelector(selector)?.scrollIntoView({ block: "center" }), selector);
  await page.waitForTimeout(300);
}

async function openTile(page, projectId, label, type) {
  const section = type === "character" ? "character" : "edit";
  const tag = type === "character" ? "flow-character-tile" : "flow-image-tile";
  await revealTile(page, tileSelector(label, tag));
  await click(page, tileSelector(label, tag), `Open Flow ${type} details`);
  await page.waitForURL(`**/project/${projectId}/${section}/*`, { timeout: 8000 });
  return entityId(page, projectId, section);
}

async function fileChooser(page, selector, label, file) {
  const pending = page.waitForFileChooser({ timeout: 10000 });
  pending.catch(() => {});
  await click(page, selector, label);
  const chooser = await pending;
  await chooser.setFiles(file);
}

async function mediaTitle(page, projectId, id) {
  const suffix = `/edit/${id}`;
  const selector = 'input.editable-text-input';
  await ready(page, projectId, suffix, selector);
  await page.waitForFunction(selector => Boolean(document.querySelector(selector)?.value), selector, { timeout: 8000 });
  const title = await page.evaluate(selector => document.querySelector(selector).value, selector);
  return title;
}

async function markStale(page) {
  await page.evaluate(grid => document.querySelectorAll(grid).forEach(e => e.setAttribute("data-gflow-stale", "")), GRID);
}

// Wait until the grid that was on screen has been replaced and the new view has rendered.
async function settleGrid(page) {
  await page.waitForFunction(({ grid, empty }) => !document.querySelector(`${grid}[data-gflow-stale]`) &&
    !document.querySelector("flow-loading-tile") &&
    (document.querySelector(grid) !== null || new RegExp(empty.source, empty.flags).test(document.body.innerText)),
  { grid: GRID, empty: { source: EMPTY_VIEW.source, flags: EMPTY_VIEW.flags } }, { timeout: 12000 });
  await page.waitForTimeout(500);
}

// Search reaches media filed inside collections, which the root grid no longer lists.
async function searchMedia(page, projectId, name) {
  await ready(page, projectId);
  await page.fill(SEARCH, name);
  // Results replace the grid after a loading phase; an empty grid alone does not mean "no match".
  await page.waitForFunction(({ grid, query, none }) => !document.querySelector("flow-loading-tile") && (
    [...document.querySelectorAll(grid)].some(tile => (tile.getAttribute("aria-label") ?? "").toLowerCase().includes(query)) ||
    new RegExp(none.source, none.flags).test(document.body.innerText)),
  { grid: GRID, query: name.toLowerCase(), none: { source: SEARCH_SETTLED.source, flags: SEARCH_SETTLED.flags } },
  { timeout: 15000 });
  let previous = -1;
  for (let round = 0; round < 8; round++) {
    await page.waitForTimeout(500);
    const count = await page.evaluate(selector => document.querySelectorAll(selector).length,
      tileSelector(name, "flow-image-tile img"));
    if (count === previous) return count;
    previous = count;
  }
  return previous;
}

const PICKER_SEARCH_ATTEMPTS = 7;

function pickerMatches({ options, name, thumbnail }) {
  const matches = [...document.querySelectorAll(options)].flatMap((node, index) => {
    if (!node.checkVisibility() || !(node.getAttribute("aria-label") === name ||
        node.innerText.trim().split("\n")[0] === name)) return [];
    const source = node.querySelector("img")?.getAttribute("src") ?? "";
    return !thumbnail || source.split(/[=?]/, 1)[0] === thumbnail ? [index] : [];
  });
  return matches.length ? matches : null;
}

async function mediaPickerChoose(page, name, confirmSelection = true, thumbnail = null) {
  const field = '.cdk-overlay-pane input[aria-label="搜索资源"], .cdk-overlay-pane input[aria-label="Search assets"]';
  const options = ".cdk-overlay-pane [role=option], .cdk-overlay-pane .asset-item";
  const args = { options, name, thumbnail };
  // L1 final sh070: a frame uploaded minutes earlier (a cache hit, so no index wait) was still missing
  // from the frame picker's search for ~1 minute. Search again before giving up.
  for (let attempt = 0; ; attempt++) {
    const searchable = await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), field);
    if (searchable) {
      await page.fill(field, "");
      await page.fill(field, name);
    }
    const found = await page.waitForFunction(pickerMatches, args, { timeout: 8500 }).then(() => true, () => false);
    if (found) break;
    if (!searchable || attempt >= PICKER_SEARCH_ATTEMPTS - 1) {
      throw new FlowError("picker_stale", "Flow's media picker did not list the uploaded media.");
    }
  }
  const matches = await page.evaluate(pickerMatches, args);
  if (matches?.length !== 1) throw new FlowError("ambiguous_reference", "Flow exposes multiple media with this title.");
  await click(page, `css=${options} >> nth=${matches[0]}`, "Select verified project media");
  const confirm = ".cdk-overlay-pane button.detail-add-to-prompt-btn";
  if (confirmSelection && await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), confirm)) {
    await click(page, confirm, "Attach chosen project media");
  }
}

async function allMedia(page, projectId) {
  await ready(page, projectId);
  const all = await select(page, "mat-nav-list button", /(?:^|\n)(所有媒体|All media)$/i);
  await click(page, all, "Show all project media");
}

async function collectionView(page, projectId, id, { fresh = false } = {}) {
  if (fresh) {
    // The in-app view is not refreshed after a drag into the collection; load it from the server.
    await page.goto(`${projectUrl(projectId)}/collection/${id}`);
    await ready(page, projectId, `/collection/${id}`);
    await settleGrid(page);
    return scanGrid(page);
  }
  await ready(page, projectId);
  await markStale(page);
  await click(page, `mat-nav-list [data-item-id=${css(id)}] button`, "Open project collection");
  await page.waitForURL(`**/project/${projectId}/collection/${id}`, { timeout: 8000 });
  await settleGrid(page);
  return scanGrid(page);
}

async function replaceText(page, selector, value, commitKey) {
  await page.focus(selector);
  await page.keyboard.press("ControlOrMeta+a");
  if (value) await page.keyboard.paste(value);
  else await page.keyboard.press("Backspace");
  // Commit only once the field holds the new text; a blur that fires first saves the old model value.
  await page.waitForFunction(({ selector, value }) => {
    const field = document.querySelector(selector.replace(/^css=/, ""));
    return field && (field.value ?? field.textContent) === value;
  }, { selector, value }, { timeout: 5000 });
  await page.waitForTimeout(250);
  if (commitKey) await page.keyboard.press(commitKey);
}

// --- Flow agent settings (project memories) -------------------------------------------

async function agentState(page) {
  return page.evaluate(({ agent, panel }) => ({
    panel: Boolean(document.querySelector(panel)?.checkVisibility()),
    settings: Boolean(document.querySelector("flow-unified-settings-view")?.checkVisibility()),
    editor: Boolean(document.querySelector("flow-prompt-box")?.checkVisibility()),
    agent: [...document.querySelectorAll(agent)].find(e => e.checkVisibility())?.innerText.trim() ?? null,
  }), { agent: AGENT, panel: AGENT_PANEL });
}

// Agent mode survives reloads and hides the media composer, so every caller restores it.
async function leaveAgentMode(page) {
  await page.waitForFunction(panel => Boolean(document.querySelector("flow-prompt-box")?.checkVisibility() ||
    document.querySelector(panel)?.checkVisibility()), AGENT_PANEL, { timeout: 15000 });
  let state = await agentState(page);
  if (state.settings) {
    await click(page, `${AGENT_PANEL} button[aria-label="返回"], ${AGENT_PANEL} button[aria-label="Back"]`,
      "Back from agent settings");
    await page.waitForTimeout(500);
    state = await agentState(page);
  }
  if (state.panel) {
    await click(page, await select(page, "button", /^(关闭|Close)$/i), "Close Flow agent panel");
    await wait(page, AGENT, 8000);
    state = await agentState(page);
  }
  if (state.agent && state.agent !== "spark_off") {
    await click(page, AGENT, "Leave Flow agent mode");
    await page.waitForFunction(agent => [...document.querySelectorAll(agent)]
      .some(e => e.checkVisibility() && e.innerText.trim() === "spark_off"), AGENT, { timeout: 8000 });
  }
}

const rpcRequests = new Map();

async function startRpcCapture(page) {
  rpcRequests.clear();
  await page.cdp("Network.enable", {});
  await page.events();
}

async function stopRpcCapture(page) {
  rpcRequests.clear();
  await page.cdp("Network.disable", {}).catch(() => null);
}

function parseBatch(body, rpc) {
  const payloads = [];
  for (const line of body.split("\n")) {
    if (!line.trim().startsWith("[")) continue;
    let rows;
    try { rows = JSON.parse(line); } catch { continue; }
    for (const row of rows) {
      if (Array.isArray(row) && row[0] === "wrb.fr" && row[1] === rpc && typeof row[2] === "string") {
        try { payloads.push(JSON.parse(row[2])); } catch { /* ignore a malformed frame */ }
      }
    }
  }
  return payloads;
}

// Return the responses of one batchexecute RPC that finished since the previous call.
// Requests still in flight stay tracked, because page.events() drains the buffer.
async function collectRpcEvents(page) {
  for (const event of await page.events()) {
    const id = event.params?.requestId;
    if (event.method === "Network.requestWillBeSent" && /\/batchexecute/.test(event.params.request?.url ?? "")) {
      const rpcs = (new URL(event.params.request.url).searchParams.get("rpcids") ?? "").split(",");
      rpcRequests.set(id, { rpcs, finished: false, post: event.params.request.postData ?? "" });
    } else if (event.method === "Network.loadingFinished" && rpcRequests.has(id)) {
      rpcRequests.get(id).finished = true;
    } else if (event.method === "Network.loadingFailed") {
      rpcRequests.delete(id);
    }
  }
}

async function rpcPayloads(page, rpc) {
  await collectRpcEvents(page);
  const payloads = [];
  for (const [requestId, request] of rpcRequests) {
    if (!request.finished || !request.rpcs.includes(rpc)) continue;
    rpcRequests.delete(requestId);
    const response = await page.cdp("Network.getResponseBody", { requestId }).catch(() => null);
    if (response?.body) payloads.push(...parseBatch(response.body, rpc));
  }
  return payloads;
}

// Kcr7Ub returns the project settings, whose memory list is [[id, title, description, enabled?, ...]].
function memoryEntries(payload) {
  // A project without memories answers [[null,null,null,null,1]] (L1, resident project): an empty list.
  if (Array.isArray(payload?.[0]) && payload[0].length >= 5 && payload[0][1] == null) return [];
  const list = payload?.[0]?.[1]?.[1];
  if (!Array.isArray(list)) return null;
  return list.filter(Array.isArray).map(entry => ({
    id: typeof entry[0] === "string" ? entry[0] : null, name: entry[1] ?? "", description: entry[2] ?? "",
  }));
}

async function memoryCards(page) {
  return page.evaluate(({ cards, title, description, toggle }) => [...document.querySelectorAll(cards)].map(card => ({
    name: card.querySelector(title)?.value ?? "",
    description: card.querySelector(description)?.value ??
      card.querySelector(".description-preview")?.textContent ?? "",
    enabled: card.querySelector(toggle)?.getAttribute("aria-checked") === "true",
  })), { cards: MEMORY_CARD, title: MEMORY_TITLE, description: MEMORY_DESCRIPTION, toggle: MEMORY_SWITCH });
}

function bindMemoryIds(cards, entries) {
  return cards.map(card => {
    let matches = (entries ?? []).filter(entry => entry.name === card.name && entry.description === card.description);
    if (!matches.length) matches = (entries ?? []).filter(entry => entry.name === card.name);
    if (matches.length !== 1 || cards.filter(other => other.name === card.name).length !== 1) return { ...card, id: null };
    // The server copy is authoritative for the text; the card only contributes its switch state.
    return { ...card, id: matches[0].id, description: matches[0].description };
  });
}

// Wait for a settings response, then pair the server's memory IDs with the visible cards.
async function readMemories(page, timeout = 8000) {
  const deadline = Date.now() + timeout;
  let entries = null;
  while (Date.now() < deadline) {
    await page.waitForTimeout(600);
    const latest = (await rpcPayloads(page, "Kcr7Ub")).map(memoryEntries).filter(Boolean).at(-1);
    if (latest) entries = latest;
    if (entries) {
      const cards = await memoryCards(page);
      if (cards.length === entries.length) return bindMemoryIds(cards, entries);
    }
  }
  return entries ? bindMemoryIds(await memoryCards(page), entries) : null;
}

async function openAgentSettings(page) {
  const state = await agentState(page);
  if (state.agent === "spark_off") await click(page, AGENT, "Enter Flow agent mode");
  await click(page, AGENT_SETTINGS, "Open project agent settings");
  await wait(page, "flow-memory-section", 10000);
}

// 2K plates converted to PNG took longer than 35 s to appear in a large project grid (L1).
async function waitForTile(page, name, tag, timeout = 150000) {
  await page.waitForSelector(tileSelector(name, tag), { state: "visible", timeout });
}

// Block until Flow answers a write RPC, so the next edit cannot race a form refresh.
async function awaitRpc(page, rpc, timeout = 10000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const payloads = await rpcPayloads(page, rpc);
    if (payloads.length) return payloads.at(-1);
    await page.waitForTimeout(250);
  }
  throw new FlowError("save_unconfirmed", `Flow did not confirm the ${rpc} write.`);
}

// The character form renders before its values arrive; a loaded form always has a name.
async function characterRecord(page) {
  await wait(page, PERSONALITY);
  await page.waitForFunction(() => Boolean(document.querySelector("form input.name-input")?.value), undefined,
    { timeout: 10000 });
  await page.waitForTimeout(300);
  return page.evaluate(selector => {
    const field = document.querySelector(selector);
    const voice = [...field.closest("form").querySelectorAll("button")]
      .find(button => button.innerText.includes("voice_selection"))?.innerText.split("\n").at(-1);
    return {
      name: document.querySelector("form input.name-input").value, description: field.value,
      voice: voice && !/选择语音|Select voice/i.test(voice) ? voice : null,
    };
  }, PERSONALITY);
}

// Block until a finished RPC carried this entity ID, i.e. Flow has stored the entity.
async function awaitStored(page, entity, timeout = 10000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    await collectRpcEvents(page);
    for (const [requestId, request] of rpcRequests) {
      if (!request.finished) continue;
      rpcRequests.delete(requestId);
      if (decodeURIComponent(request.post).includes(entity)) return;
      const response = await page.cdp("Network.getResponseBody", { requestId }).catch(() => null);
      if (response?.body?.includes(entity)) return;
    }
    await page.waitForTimeout(250);
  }
  throw new FlowError("save_unconfirmed", "Flow did not confirm the new entity.");
}
