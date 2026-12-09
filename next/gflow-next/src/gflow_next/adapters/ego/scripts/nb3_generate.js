const SETTINGS = 'button[aria-label="设置触发器"], button[aria-label="Settings trigger"]';
const PANE = ".cdk-overlay-pane flow-prompt-box-settings";
const MODEL = `${PANE} button[aria-label="选择模型系列"], ${PANE} button[aria-label="Select model family"]`;
const RADIO = `${PANE} button[role="radio"]`;
const SUBMIT = 'flow-prompt-box button[aria-label="开始生成"], flow-prompt-box button[aria-label="Start generation"]';
const ADD_REF = 'flow-prompt-box button[aria-label="在提示框中添加素材"], flow-prompt-box button[aria-label="Add asset to prompt"]';
const MENU_RADIO = '[role="menuitemradio"]';

function quoteAmount(text) {
  const match = text?.trim().match(/^(?:生成将消耗\s*|(?:Generating|Generation) will (?:use|cost)\s*)(\d+)\s*(?:个点数|点|credits?)\.?$/i);
  return match ? Number(match[1]) : null;
}

async function settings(page, aspect, resolution) {
  await click(page, SETTINGS, "Open image composer settings");
  await choose(page, RADIO, /(?:^|\n)(图片|Image)$/i, "Select image generation mode");
  const currentModel = await page.evaluate(selector => document.querySelector(selector)?.innerText, MODEL);
  if (!currentModel?.includes("Nano Banana 3")) {
    await click(page, MODEL, "Open image model menu");
    await choose(page, MENU_RADIO, /Nano Banana 3/i, "Select Nano Banana 3");
  }
  const aspectButton = await select(page, `${PANE} button`, /^(宽高比|Aspect ratio)[:：]/i);
  const currentAspect = await page.evaluate(selector => [...document.querySelectorAll(selector)]
    .find(e => /^(宽高比|Aspect ratio)[:：]/i.test(e.getAttribute("aria-label") ?? ""))?.getAttribute("aria-label"), `${PANE} button`);
  if (currentAspect?.replace(/^(宽高比|Aspect ratio)[:：]\s*/i, "") !== aspect) {
    await click(page, aspectButton, "Open image aspect ratios");
    await choose(page, MENU_RADIO, new RegExp(`(?:^|[^\\d:])${aspect}(?:$|[^\\d:])`), "Choose requested aspect ratio");
  }
  await choose(page, RADIO, exact(resolution), "Set image output resolution");
  await choose(page, RADIO, /^x1$/i, "Set single image output");
}

async function readQuote(page, aspect, resolution) {
  const values = await page.evaluate(({ pane, model }) => {
    const root = document.querySelector(pane);
    if (!root?.checkVisibility()) return null;
    return {
      model: document.querySelector(model)?.innerText.split("\n")[0].trim(),
      aspect: [...root.querySelectorAll("button[aria-label]")].map(e => e.getAttribute("aria-label"))
        .find(label => /^(宽高比|Aspect ratio)[:：]/i.test(label)),
      selected: [...root.querySelectorAll('button[aria-checked="true"]')].map(e => e.innerText.trim()),
      quote: root.querySelector("flow-credit-cost-label.settings-credit-cost")?.innerText.trim(),
    };
  }, { pane: PANE, model: MODEL });
  const valid = values && /^(?:🍌\s*)?Nano Banana 3$/.test(values.model) &&
    values.aspect?.replace(/^(宽高比|Aspect ratio)[:：]\s*/i, "") === aspect &&
    values.selected.some(label => /(?:^|\n)(图片|Image)$/i.test(label)) &&
    values.selected.includes("x1") && values.selected.includes(resolution);
  if (!valid) throw new FlowError("settings_mismatch", "Could not verify image model, ratio, resolution and count.");
  const quote = quoteAmount(values.quote);
  if (quote !== 0) {
    throw new FlowError(quote === null ? "quote_unknown" : "quote_nonzero", "Flow must explicitly quote zero credits.");
  }
  return quote;
}

async function preparePrompt(page, prompt, characters, images) {
  const clear = 'flow-prompt-box button[aria-label="清除提示"], flow-prompt-box button[aria-label="Clear prompt"]';
  if (await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), clear)) {
    await click(page, clear, "Clear previous composer draft");
  }
  await page.focus(EDITOR);
  for (const character of characters) {
    await page.keyboard.insertText("@");
    await mediaPickerChoose(page, character.name);
    await page.keyboard.press("End");
    await page.keyboard.insertText(" ");
  }
  await page.keyboard.paste(prompt);
  for (const image of images) {
    await click(page, ADD_REF, "Open image reference picker");
    await mediaPickerChoose(page, image.name);
  }
  const readback = await page.evaluate(({ editor, prompt, characters, imageCount }) => {
    const target = document.querySelector(editor);
    const mentionNames = [...target.querySelectorAll(".mention-chip")].map(e => e.innerText.trim());
    const chips = target.closest("flow-prompt-box").querySelectorAll(".chip-image-wrapper img");
    const textOk = target.innerText.endsWith(prompt.trim()) || target.textContent.endsWith(prompt.trim());
    return textOk && JSON.stringify(mentionNames) === JSON.stringify(characters) &&
      chips.length === characters.length + imageCount;
  }, { editor: EDITOR, prompt, characters: characters.map(character => character.name), imageCount: images.length });
  if (!readback) throw new FlowError("prompt_mismatch", "Flow did not retain the requested prompt and reference counts.");
}

async function loadGate(file, projectId) {
  const ledger = await fs.readFile(file, "utf8").then(JSON.parse).catch(error => {
    if (error.code === "ENOENT") return {};
    throw error;
  });
  const state = ledger[projectId] ?? { count: 0, last_at: 0, activity_count: 0, activity_at: 0 };
  return { ledger, state };
}

// Pacing belongs to the caller (scheduler FlowLane); limits apply only when the caller passes them.
function guardSubmission(state, now, limits = {}) {
  if (state.pending) {
    throw new FlowError("pending_submission", "A previous Flow submission requires reconciliation.");
  }
  if (limits.max_submissions != null && state.count >= limits.max_submissions) {
    throw new FlowError("submission_limit", "The caller's Flow submission limit has been reached.");
  }
  if (limits.min_interval_s != null && now - state.last_at < limits.min_interval_s * 1000) {
    throw new FlowError("cooldown", "The caller's Flow submission interval has not elapsed.");
  }
}

async function resultState(page) {
  return page.evaluate(() => {
    const tiles = [...document.querySelectorAll("flow-grid-tile-container")];
    const images = tiles.flatMap((tile) => {
      const name = tile.getAttribute("aria-label");
      const image = tile.querySelector("flow-image-tile img");
      return name && image?.getAttribute("src")
        ? [{ name, src: image.getAttribute("src"), loaded: image.complete && Boolean(image.naturalWidth) }] : [];
    });
    const errors = [...document.querySelectorAll('flow-grid-tile-container, [role="alert"], [role="status"], flow-snackbar')]
      .filter(e => e.checkVisibility()).map(e => e.innerText).join("\n");
    const pending = tiles.some(tile => /正在生成|生成中|Generating|In progress/i.test(tile.innerText) ||
      Boolean(tile.querySelector('[role=progressbar], mat-progress-spinner, flow-loading-tile, flow-generating-tile')));
    return { images, errors, pending };
  });
}

async function findResult(page, projectId, before, timings) {
  const deadline = Date.now() + 180000;
  const start = performance.now();
  let acknowledgedAt;
  const previous = new Set(before.images.map(image => image.src));
  while (Date.now() < deadline) {
    const state = await resultState(page);
    if (ACTIVITY.test(state.errors)) throw new FlowError("unusual_activity", "Flow reported unusual activity.");
    if (!acknowledgedAt && state.pending && !before.pending) {
      acknowledgedAt = performance.now();
      timings.submit_ack = Math.round(acknowledgedAt - start) / 1000;
    }
    const candidates = state.images.filter(image => image.loaded && !previous.has(image.src));
    if (candidates.length > 1) throw new FlowError("ambiguous_result", "More than one new Flow image appeared.");
    if (candidates.length === 1) {
      const [{ name, src }] = candidates;
      await click(page, `flow-grid-tile-container flow-image-tile img[src=${css(src)}]`, "Open new image result");
      await page.waitForURL(`**/project/${projectId}/edit/*`, { timeout: 8000 });
      const id = await entityId(page, projectId, "edit");
      if (!acknowledgedAt) timings.submit_ack = null;
      timings.result = Math.round(performance.now() - (acknowledgedAt ?? start)) / 1000;
      return { id, name };
    }
    await page.waitForTimeout(1000);
  }
  timings.result = Math.round(performance.now() - (acknowledgedAt ?? start)) / 1000;
  throw new FlowError("result_timeout", "A unique new Flow image could not be verified.");
}

// The menu item renders as "1K\n原始大小 (1K)"; upscaled sizes say "已高清重塑"/"Upscaled".
function originalOptionPattern(resolution) {
  return new RegExp(`(?:^|\\s)${resolution}\\s+(?:原始大小|Original size)`, "i");
}

async function downloadOriginal(page, output, resolution) {
  const menu = '[role="menuitem"]';
  const pattern = originalOptionPattern(resolution);
  await click(page, DOWNLOAD, "Open image download options");
  await page.waitForFunction(({ menu, source, flags }) => [...document.querySelectorAll(menu)]
    .some(e => e.checkVisibility() && new RegExp(source, flags).test(e.innerText ?? "")),
  { menu, source: pattern.source, flags: pattern.flags }, { timeout: 8000 });
  const original = await select(page, menu, pattern);
  const pending = page.waitForEvent("download", { timeout: 40000 });
  pending.catch(() => {});
  await click(page, original, "Download original generated image");
  const download = await pending;
  await download.saveAs(output);
}

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, aspect, resolution, prompt, characters, images, checkpoint, gate } = params;
  const { ledger, state } = await loadGate(gate, projectId);
  const limits = { max_submissions: params.max_submissions, min_interval_s: params.min_interval_s };
  if (!params.quote_only) guardSubmission(state, Date.now(), limits);
  await measure(timings, "project_ready", async () => {
    for (const ref of characters) {
      await ready(page, projectId, `/character/${ref.id}`, PERSONALITY);
      await page.waitForFunction(name => document.querySelector("form input.name-input")?.value === name,
        ref.name, { timeout: 8000 }).catch(() => {
        throw new FlowError("character_mismatch", "The character ID and name do not agree.");
      });
    }
    for (const ref of images) {
      if (await mediaTitle(page, projectId, ref.id) !== ref.name) {
        throw new FlowError("media_mismatch", "The media ID and upload name do not agree.");
      }
    }
    await allMedia(page, projectId);
  });
  const before = await resultState(page);
  if (ACTIVITY.test(before.errors)) {
    throw new FlowError("unusual_activity", "Flow is displaying an unusual activity warning.");
  }
  await measure(timings, "attach", async () => {
    await settings(page, aspect, resolution);
    await page.keyboard.press("Escape");
    await preparePrompt(page, prompt, characters, images);
  });
  fields.credits = await measure(timings, "quote", async () => {
    await click(page, SETTINGS, "Read final credit quote");
    if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
    return readQuote(page, aspect, resolution);
  });
  await page.keyboard.press("Escape");
  await assertProject(page, projectId);
  if (params.quote_only) return {};
  await wait(page, SUBMIT);
  guardSubmission(state, Date.now(), limits);
  const phase = { project_id: projectId, phase: "sending", credits: 0 };
  await writeJson(checkpoint, phase);
  ledger[projectId] = state;
  Object.assign(state, { count: state.count + 1, last_at: Date.now(), pending: checkpoint });
  await writeJson(gate, ledger);
  let result;
  try {
    await page.click(SUBMIT, { label: "Submit zero-credit NB3 image" });
    result = await findResult(page, projectId, before, timings);
  } catch (error) {
    if (error.code === "unusual_activity") {
      state.activity_count += 1;
      state.activity_at = Date.now();
      await writeJson(gate, ledger);
    }
    throw error;
  }
  fields.media_id = result.id;
  fields.phase = "accepted";
  await writeJson(checkpoint, { ...phase, ...fields });
  delete state.pending;
  await writeJson(gate, ledger);
  await measure(timings, "download", () => downloadOriginal(page, params.output, resolution));
  return { output: params.output };
}
