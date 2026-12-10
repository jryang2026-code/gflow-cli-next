const SETTINGS = 'button[aria-label="设置触发器"], button[aria-label="Settings trigger"]';
const PANE = ".cdk-overlay-pane flow-prompt-box-settings";
const MODEL = `${PANE} button[aria-label="选择模型系列"], ${PANE} button[aria-label="Select model family"]`;
const RADIO = `${PANE} button[role="radio"]`;
const SUBMIT = 'flow-prompt-box button[aria-label="开始生成"], flow-prompt-box button[aria-label="Start generation"]';
const ADD_REF = 'flow-prompt-box button[aria-label="在提示框中添加素材"], flow-prompt-box button[aria-label="Add asset to prompt"]';
const MENU_RADIO = '[role="menuitemradio"], [role="menuitem"]';
const CLEAR = 'flow-prompt-box button[aria-label="清除提示"], flow-prompt-box button[aria-label="Clear prompt"]';

function quoteAmount(text) {
  const match = text?.trim().match(/^(?:生成将消耗\s*|(?:Generating|Generation) will (?:use|cost)\s*)(\d+)\s*(?:个点数|点|credits?)\.?$/i);
  return match ? Number(match[1]) : null;
}

async function applyModel(page, model) {
  const current = await page.evaluate(selector => document.querySelector(selector)?.innerText.split("\n")[0].trim(), MODEL);
  if (current?.replace(/^🍌\s*/, "") === model) return;
  await click(page, MODEL, "Open Flow model menu");
  await choose(page, MENU_RADIO, new RegExp(`^(?:🍌\\s*)?${exact(model).source.slice(1, -1)}(?:$|\\n)`, "i"), "Select requested Flow model");
}

// Omni's duration slider holds a position (0..12 for 3..15 s), not seconds (L1 final: value 8 was 11 s,
// quoted 36). Seconds are read from the label the panel shows next to it.
function shownSeconds(text) {
  const match = String(text ?? "").match(/(?:时长|Duration)\s*\n\s*(\d+)\s*(?:秒|s|sec(?:onds?)?)(?:\s|$)/i);
  return match ? Number(match[1]) : null;
}

async function composerReadback(page) {
  return page.evaluate(({ pane, model }) => {
    const root = document.querySelector(pane);
    if (!root?.checkVisibility()) return null;
    return {
      model: document.querySelector(model)?.innerText.split("\n")[0].trim().replace(/^🍌\s*/, ""),
      aspect: [...root.querySelectorAll("button[aria-label]")].map(e => e.getAttribute("aria-label"))
        .find(label => /^(宽高比|Aspect ratio)[:：]/i.test(label))?.replace(/^(宽高比|Aspect ratio)[:：]\s*/i, ""),
      selected: [...root.querySelectorAll('button[aria-checked="true"]')].map(e => e.innerText.trim()),
      durationText: root.innerText,
      quote: root.querySelector("flow-credit-cost-label.settings-credit-cost")?.innerText.trim(),
    };
  }, { pane: PANE, model: MODEL }).then(values => values && { ...values, duration: shownSeconds(values.durationText) });
}

async function readComposerQuote(page, params, fields, verify, trigger = SETTINGS) {
  await click(page, trigger, "Read final Flow credit quote");
  const values = await composerReadback(page);
  if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
  if (!values || !verify(values)) {
    throw new FlowError("settings_mismatch", "Flow did not retain the requested generation settings.");
  }
  fields.model = values.model;
  fields.settings = values.selected;
  fields.credits = quoteAmount(values.quote);
  await page.keyboard.press("Escape");
  if (fields.credits === null) throw new FlowError("quote_unknown", "Flow did not expose a numeric credit quote.");
  if (!params.quote_only) requireQuote(params, fields.credits);
}

async function clearPrompt(page) {
  if (await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), CLEAR)) {
    await click(page, CLEAR, "Clear previous composer draft");
  }
}

async function preparePrompt(page, prompt, characters, images) {
  await page.focus(EDITOR);
  for (const character of characters) {
    await page.keyboard.insertText("@");
    await mediaPickerChoose(page, character.name);
    await page.keyboard.press("End");
    await page.keyboard.insertText(" ");
  }
  prompt = prompt.trim();  // a trailing newline would paste an empty paragraph (L1)
  await page.keyboard.paste(prompt);
  for (const image of images) {
    await click(page, ADD_REF, "Open image reference picker");
    await mediaPickerChoose(page, image.name, true, image.thumbnail);
  }
  const readback = await page.evaluate(({ editor, prompt, characters, imageCount }) => {
    const target = document.querySelector(editor);
    const mentions = [...target.querySelectorAll(".mention-chip")].map(node => ({
      id: node.getAttribute("data-entity-id"), name: node.innerText.trim(),
    }));
    const chips = target.closest("flow-prompt-box").querySelectorAll(".chip-image-wrapper img");
    // Paragraph breaks read back as one or more newlines; compare line by line, ignoring blank lines.
    const norm = text => text.replace(/\s*\n\s*/g, "\n").trim();
    const textOk = norm(target.innerText).endsWith(norm(prompt)) || target.textContent.endsWith(prompt.trim());
    return textOk && JSON.stringify(mentions) === JSON.stringify(characters) &&
      chips.length === characters.length + imageCount;
  }, { editor: EDITOR, prompt, characters, imageCount: images.length });
  if (!readback) throw new FlowError("prompt_mismatch", "Flow did not retain the requested prompt and reference counts.");
}

async function verifyReferences(page, projectId, characters, images) {
  for (const ref of characters) {
    await ready(page, projectId, `/character/${ref.id}`, PERSONALITY);
    await page.waitForFunction(name => document.querySelector("form input.name-input")?.value === name,
      ref.name, { timeout: 8000 }).catch(() => {
      throw new FlowError("character_mismatch", "The character ID and name do not agree.");
    });
  }
  // Locally uploaded references have content-addressed names established by ensure_media.
  for (const ref of images.filter(image => !image.cached_upload)) {
    const title = await mediaTitle(page, projectId, ref.id);
    if (ref.name !== null && title !== ref.name) {
      throw new FlowError("media_mismatch", "The media ID and title do not agree.");
    }
    ref.name = title;
    ref.thumbnail = await page.evaluate(() => {
      const image = document.querySelector('button.thumbnail-button[aria-current="true"] img, img.image.clickable');
      return image?.getAttribute("src")?.split(/[=?]/, 1)[0] ?? null;
    });
  }
  for (const ref of freshUploads(images)) await awaitPickerIndex(page, projectId, ref.name);
  await allMedia(page, projectId);
}

// An image uploaded moments ago is in the grid but not yet in the composer's asset picker (L1: the
// picker answered "未找到资源" until the page was reloaded about a minute later).
function freshUploads(images) {
  return images.filter(image => image.cached_upload && !image.cache_hit && image.name);
}

async function awaitPickerIndex(page, projectId, name, timeout = 120000) {
  const field = '.cdk-overlay-pane input[aria-label="搜索资源"], .cdk-overlay-pane input[aria-label="Search assets"]';
  const options = ".cdk-overlay-pane [role=option], .cdk-overlay-pane .asset-item";
  const deadline = Date.now() + timeout;
  for (let round = 0; ; round++) {
    if (round) {
      await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 });
    }
    await ready(page, projectId);
    await click(page, ADD_REF, "Open image reference picker");
    await wait(page, field, 10000);
    await page.fill(field, name);
    const found = await page.waitForFunction(pickerMatches, { options, name, thumbnail: null }, { timeout: 8000 })
      .then(() => true, () => false);
    await page.keyboard.press("Escape");
    if (found) return;
    if (Date.now() > deadline) {
      throw new FlowError("picker_stale", "The uploaded reference never appeared in the asset picker.");
    }
    await page.waitForTimeout(10000);
  }
}

async function loadGate(file, projectId) {
  const ledger = await fs.readFile(file, "utf8").then(JSON.parse).catch(error => {
    if (error.code === "ENOENT") return {};
    throw error;
  });
  return { ledger, state: ledger[projectId] ?? { count: 0, last_at: 0 } };
}

function guardSubmission(state) {
  if (state.pending) {
    throw new FlowError("pending_submission", "A previous Flow submission requires reconciliation.");
  }
}

async function submitAvailable(page, selector = SUBMIT) {
  return page.evaluate(selector => {
    const button = document.querySelector(selector);
    const reasons = button?.parentElement.getAttribute("aria-describedby")?.split(" ")
      .map(id => document.getElementById(id)?.textContent.trim()).filter(Boolean);
    return {
      enabled: Boolean(button && !button.disabled && button.getAttribute("aria-disabled") !== "true"),
      reason: reasons?.join(" ") || null,
    };
  }, selector);
}

function requireQuote(params, quote) {
  const expected = params.expected_credits ?? 0;
  const limit = params.max_credits ?? 0;
  if (!Number.isSafeInteger(quote) || quote < 0) {
    throw new FlowError("quote_unknown", "Flow did not expose a numeric credit quote.");
  }
  if (quote !== expected) {
    const message = expected === 0 ? "Flow must explicitly quote zero credits."
      : `Flow quote ${quote} != expected ${expected}; not submitted.`;
    throw new FlowError(expected === 0 ? "quote_nonzero" : "quote_mismatch", message);
  }
  if (!Number.isSafeInteger(limit) || quote > limit) {
    throw new FlowError("credit_cap", "Flow quote exceeds the reserved credit limit.");
  }
}

async function journaledSubmit(params, page, fields, accept, { selector = SUBMIT, suffix = "", dispatch = null } = {}) {
  const { project_id: projectId, checkpoint, gate } = params;
  const { ledger, state } = await loadGate(gate, projectId);
  guardSubmission(state);
  await assertProject(page, projectId, suffix);
  if (params.quote_only) throw new FlowError("quote_only", "Quote-only mode cannot submit.");
  requireQuote(params, fields.credits);
  if (await activityShown(page)) throw new FlowError("unusual_activity", "Flow is displaying an unusual activity warning.");
  await wait(page, selector);
  const availability = await submitAvailable(page, selector);
  fields.submit_enabled = availability.enabled;
  if (!availability.enabled) {
    throw new FlowError("submit_disabled", availability.reason ?? "Flow did not enable the generation control.");
  }
  const sending = { project_id: projectId, phase: "sending", credits: fields.credits, media_id: null };
  await writeJson(checkpoint, sending);
  ledger[projectId] = state;
  Object.assign(state, { count: (state.count ?? 0) + 1, last_at: Date.now(), pending: checkpoint });
  await writeJson(gate, ledger);
  if (dispatch) await dispatch();
  else await page.click(selector, { label: "Submit quoted Flow operation" });
  const results = await accept();
  fields.media_id = results[0].id;
  fields.media_ids = results.map(result => result.id);
  fields.phase = "accepted";
  await writeJson(checkpoint, { ...sending, ...fields });
  delete state.pending;
  await writeJson(gate, ledger);
  return results;
}

async function resultState(page, tag) {
  return page.evaluate(tag => {
    const tiles = [...document.querySelectorAll("flow-grid-tile-container")];
    const media = tiles.flatMap(tile => {
      if (tile.querySelector("flow-pending-tile")) return [];
      const name = tile.getAttribute("aria-label");
      const preview = (Array.isArray(tag) ? tag : [tag]).map(selector =>
        [...tile.querySelectorAll(selector)].find(node => node.getAttribute("src") || node.getAttribute("poster")))
        .find(Boolean);
      const attribute = preview?.getAttribute("src") ? "src" : "poster";
      const src = preview?.getAttribute(attribute);
      const loaded = preview?.tagName === "IMG" ? preview.complete && Boolean(preview.naturalWidth) : Boolean(src);
      return name && src ? [{ name, src, attribute, loaded, element: preview.tagName.toLowerCase() }] : [];
    });
    const errors = [...document.querySelectorAll('flow-grid-tile-container, [role="alert"], [role="status"], flow-snackbar')]
      .filter(e => e.checkVisibility()).map(e => e.innerText).join("\n");
    const pending = tiles.some(tile => /正在生成|生成中|Generating|In progress/i.test(tile.innerText) ||
      Boolean(tile.querySelector('[role=progressbar], mat-progress-spinner, flow-loading-tile, flow-generating-tile, flow-pending-tile')));
    return { media, errors, pending };
  }, tag);
}

function resultSelector(tag, result) {
  const parent = (Array.isArray(tag) ? tag : [tag]).find(selector => selector.endsWith(` ${result.element}`));
  return `${GRID} ${parent}[${result.attribute}=${css(result.src)}]`;
}

// New generations are prepended to the grid. Older media that scroll into the virtual grid window
// later (L1: sh020 saw 3 "new" videos for x2) sit below the first tile seen before the submit, so only
// the leading run of unseen tiles can be this submit's results.
function newResults(previous, media) {
  const lead = [];
  for (const item of media) {
    if (previous.has(item.src)) break;
    lead.push(item);
  }
  return lead.filter(item => item.loaded);
}

async function findResults(page, projectId, before, timings, { count, tag, route, timeout }) {
  const deadline = Date.now() + timeout;
  const start = performance.now();
  let acknowledgedAt;
  const previous = new Set(before.media.map(item => item.src));
  try {
    while (Date.now() < deadline) {
      const state = await resultState(page, tag);
      if (ACTIVITY.test(state.errors)) throw new FlowError("unusual_activity", "Flow reported unusual activity.");
      if (!acknowledgedAt && state.pending && !before.pending) {
        acknowledgedAt = performance.now();
        timings.submit_ack = Math.round(acknowledgedAt - start) / 1000;
      }
      const candidates = newResults(previous, state.media);
      if (candidates.length > count) throw new FlowError("ambiguous_result", "Flow displayed more new media than requested.");
      if (candidates.length === count) {
        const results = [];
        for (const candidate of candidates) {
          const selector = resultSelector(tag, candidate);
          await revealTile(page, selector);
          await click(page, selector, "Open generated Flow result");
          await page.waitForURL(`**/project/${projectId}/${route}/*`, { timeout: 8000 });
          const id = await entityId(page, projectId, route);
          results.push({ id, name: candidate.name });
          if (results.length < candidates.length) await allMedia(page, projectId);
        }
        if (new Set(results.map(result => result.id)).size !== count) {
          throw new FlowError("ambiguous_result", "Flow did not expose a distinct ID for each generation.");
        }
        return results;
      }
      await page.waitForTimeout(1000);
    }
    throw new FlowError("result_timeout", "Flow did not expose the requested number of new results.");
  } finally {
    timings.submit_ack ??= null;
    timings.result = Math.round(performance.now() - (acknowledgedAt ?? start)) / 1000;
  }
}

async function downloadOption(page, pattern, trigger = DOWNLOAD) {
  const menu = '[role="menuitem"]';
  await click(page, trigger, "Open original download options");
  await page.waitForFunction(({ menu, source, flags }) => [...document.querySelectorAll(menu)]
    .some(e => e.checkVisibility() && new RegExp(source, flags).test(e.innerText ?? "")),
  { menu, source: pattern.source, flags: pattern.flags }, { timeout: 8000 });
  return select(page, menu, pattern);
}

async function saveDownload(page, selector, output, timeout = 40000) {
  const pending = page.waitForEvent("download", { timeout });
  pending.catch(() => {});
  await click(page, selector, "Download generated Flow media");
  const download = await pending;
  await download.saveAs(output);
}


async function menuDownload(page, output, pattern, trigger = DOWNLOAD) {
  await saveDownload(page, await downloadOption(page, pattern, trigger), output);
}

const HISTORY_VIDEO = ".editor-history-container .history-step flow-video-tile img.thumbnail";
const ACTIVE_VIDEO = "video.video-canvas";

function historyKey(url) {
  return crypto.createHash("sha256").update(url.split(/[=?]/, 1)[0]).digest("hex");
}

async function videoEditorState(page) {
  return page.evaluate(({ history, player }) => {
    const video = document.querySelector(player);
    return {
      thumbnails: [...document.querySelectorAll(history)].filter(node => node.complete && node.naturalWidth)
        .map(node => node.getAttribute("src")),
      duration: video?.duration || null,
      id: (video?.currentSrc || video?.src || "").match(/\/video\/([0-9a-f-]{36})(?:[/?#]|$)/i)?.[1] ?? null,
    };
  }, { history: HISTORY_VIDEO, player: ACTIVE_VIDEO });
}

async function selectHistoryVideo(page, params) {
  if (!params.history_key) return;
  const state = await videoEditorState(page);
  if (state.id === params.source) return;
  const items = await page.evaluate(selector => [...document.querySelectorAll(selector)]
    .map(node => node.getAttribute("src")).filter(Boolean), HISTORY_VIDEO);
  const matches = items.filter(url => historyKey(url) === params.history_key);
  if (matches.length !== 1) throw new FlowError("history_missing", "The selected history video could not be isolated.");
  await click(page, `${HISTORY_VIDEO}[src=${css(matches[0])}]`, "Open selected video history take");
  await page.waitForFunction(({ player, id }) => {
    const video = document.querySelector(player);
    return (video?.currentSrc || video?.src || "").includes(`/video/${id}`);
  }, { player: ACTIVE_VIDEO, id: params.source }, { timeout: 12000 });
}
