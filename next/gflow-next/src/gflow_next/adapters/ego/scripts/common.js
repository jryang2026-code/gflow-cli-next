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
    await page.goto(expected);
  }
  const blocked = await obstruction(page);
  if (blocked) throw new FlowError(blocked, "User action is required in Ego Lite.", "needs_user");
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
    page = await targetPage(task, label);
    fields.space_id = task.spaceId;
    fields.page_label = page.label;
    await writeJson(sessionPath, { space_id: task.spaceId, page_label: page.label });
    const blocked = await obstruction(page);
    if (blocked) throw new FlowError(blocked, "User action is required in Ego Lite.", "needs_user");
    const result = await execute({ params, task, page, timings, fields });
    console.log(JSON.stringify({ status: "ok", ...fields, ...result, timings_s: timings }));
  } catch (error) {
    const blocked = page ? await obstruction(page).catch(() => null) : null;
    const status = blocked ? "needs_user" : error.status ?? "error";
    if (status === "needs_user" && task) await task.handOff().catch(() => null);
    const code = blocked ?? error.code ?? "ego_action";
    const message = error instanceof FlowError && !blocked ? error.message
      : blocked ? "User action is required in Ego Lite."
      : "Flow did not reach the expected UI state.";
    console.log(JSON.stringify({ status, ...fields, code, message, timings_s: timings }));
  }
}

const GRID = "flow-grid-tile-container";
const DOWNLOAD = 'button[aria-label="下载媒体内容"], button[aria-label="Download media"]';

function tileSelector(label, tag) {
  return `${GRID}[aria-label=${css(label)}] ${tag}`;
}

async function openTile(page, projectId, label, type) {
  const section = type === "character" ? "character" : "edit";
  const tag = type === "character" ? "flow-character-tile" : "flow-image-tile";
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

async function listGrid(page) {
  return page.evaluate(selector => {
    const grid = document.querySelector("cdk-virtual-scroll-viewport");
    const pending = document.querySelector("flow-loading-tile, flow-generating-tile") !== null;
    const rows = [...document.querySelectorAll(selector)].flatMap(tile => {
      const name = tile.getAttribute("aria-label");
      const kind = tile.querySelector("flow-character-tile") ? "character"
        : tile.querySelector("flow-image-tile img") ? "image" : null;
      return name && kind ? [{ name, kind }] : [];
    });
    return { rows, partial: Boolean(grid && grid.scrollHeight > grid.clientHeight + 1) || pending };
  }, GRID);
}

async function waitForTile(page, name, tag, timeout = 35000) {
  const target = tileSelector(name, tag);
  await page.waitForSelector(target, { state: "visible", timeout });
}

async function mediaPickerChoose(page, name, confirmSelection = true) {
  const field = '.cdk-overlay-pane input[aria-label="搜索资源"], .cdk-overlay-pane input[aria-label="Search assets"]';
  if (await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), field)) {
    await page.fill(field, name);
  }
  const options = ".cdk-overlay-pane [role=option], .cdk-overlay-pane .asset-item";
  await page.waitForFunction(({ options, name }) => [...document.querySelectorAll(options)]
    .some(e => e.checkVisibility() && (e.getAttribute("aria-label") === name || e.innerText.trim().split("\n")[0] === name)),
  { options, name }, { timeout: 8500 });
  const pattern = new RegExp(exact(name).source.slice(0, -1) + "(?:\\n|$)", "i");
  await choose(page, options, pattern, "Select verified project media");
  const confirm = ".cdk-overlay-pane button.detail-add-to-prompt-btn";
  if (confirmSelection && await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), confirm)) {
    await click(page, confirm, "Attach chosen project media");
  }
}

async function allMedia(page, projectId) {
  await ready(page, projectId);
  const selected = await page.evaluate(() => Boolean(document.querySelector("mat-nav-list [data-item-id].selected")));
  if (selected) {
    await click(page, `mat-nav-list a[href="/project/${projectId}"]`, "Return to project library root");
  }
  const all = await select(page, "mat-nav-list button", /(?:^|\n)(所有媒体|All media)$/i);
  await click(page, all, "Show all project media");
}

async function collectionView(page, projectId, id) {
  await ready(page, projectId);
  const target = `mat-nav-list [data-item-id=${css(id)}] button`;
  await click(page, target, "Open project collection");
  return listGrid(page);
}

async function replaceText(page, selector, value, commitKey) {
  await page.focus(selector);
  await page.keyboard.press("ControlOrMeta+a");
  if (value) await page.keyboard.paste(value);
  else await page.keyboard.press("Backspace");
  if (commitKey) await page.keyboard.press(commitKey);
}
