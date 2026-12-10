const STAGE = "flow-edit-image-prompt-box";
const STAGE_EDITOR = `${STAGE} .ProseMirror`;
const STAGE_SETTINGS = `${STAGE} button.settings-trigger-button`;
const STAGE_SUBMIT = `${STAGE} button.submit-label-button, ${STAGE} button.generate-icon-button`;
const OBJECT = "button.segment-box";
const OBJECT_EDITOR = '.ProseMirror[aria-label^="请描述对"], .ProseMirror[aria-label^="Describe"]';
const EDIT_LABELS = {
  edit: /^(编辑|Edit)$/i,
  remove: /^(移除|Remove)$/i,
  recolor: /^(颜色|Colou?r)$/i,
  extract: /^(提取|Extract)$/i,
};

function objectCandidates({ object, name }) {
  const normalize = value => value?.trim().toLowerCase().replace(/\s+/g, " ") ?? "";
  const labels = [...document.querySelectorAll(object)].flatMap(button => {
    const label = button.getAttribute("aria-label");
    return label && button.checkVisibility() ? [label] : [];
  });
  const query = normalize(name);
  const exactMatches = labels.filter(label => normalize(label) === query);
  if (exactMatches.length) return exactMatches;
  const descriptiveMatches = labels.filter(label => normalize(label).includes(query) ||
    (normalize(label).length >= 4 && query.includes(normalize(label))));
  return descriptiveMatches.length ? descriptiveMatches : null;
}

async function chooseObject(page, objectName) {
  const target = { object: OBJECT, name: objectName };
  await page.waitForFunction(objectCandidates, target, { timeout: 18000 }).catch(async () => {
    const available = await page.evaluate(selector => [...document.querySelectorAll(selector)]
      .map(button => button.getAttribute("aria-label")).filter(Boolean), OBJECT);
    throw new FlowError("object_not_found", `Detected Flow objects: ${available.join(", ") || "(none)"}.`);
  });
  const labels = await page.evaluate(objectCandidates, target);
  if (labels?.length !== 1) throw new FlowError("ambiguous_object", "Multiple detected objects match this description.");
  await page.click(`${OBJECT}[aria-label=${css(labels[0])}]`, { label: "Select detected image object" });
}

async function setObjectAction(page, params) {
  const pattern = EDIT_LABELS[params.action];
  await page.waitForFunction(({ source, flags }) => [...document.querySelectorAll("button.mode-pill")]
    .some(button => button.checkVisibility() && new RegExp(source, flags).test(button.getAttribute("aria-label"))),
  { source: pattern.source, flags: pattern.flags }, { timeout: 6000 });
  await choose(page, "button.mode-pill", pattern, "Prepare requested object operation");

  if (params.action === "extract") {
    await wait(page, ".extract-panel");
    return false;
  }
  if (params.action === "edit") {
    await wait(page, OBJECT_EDITOR);
    await page.focus(OBJECT_EDITOR);
    await page.keyboard.paste(params.prompt);
    return false;
  }
  if (params.action === "recolor") {
    const input = "flow-segment-color-picker input.hex-input";
    await wait(page, input);
    await page.fill(input, params.color);
    await click(page, "flow-segment-color-picker button.done-button", "Attach native recolor operation");
  }
  await wait(page, STAGE_SETTINGS, 8000);
  if (params.prompt.trim()) {
    await page.focus(STAGE_EDITOR);
    await page.keyboard.press("End");
    await page.keyboard.insertText(" ");
    await page.keyboard.paste(params.prompt);
  }
  const change = await page.evaluate(({ editor, action, color }) => {
    const text = document.querySelector(editor)?.innerText ?? "";
    return action === "remove" ? /移除|Remove/i.test(text) : text.toLowerCase().includes(color.toLowerCase());
  }, { editor: STAGE_EDITOR, action: params.action, color: params.color });
  if (!change) throw new FlowError("object_action_mismatch", "Flow did not retain the requested object change.");
  return true;
}

const HISTORY_IMAGES = ".editor-history-container .history-step flow-image-tile img[data-media-id]";

async function historyIds(page) {
  return page.evaluate(selector => [...document.querySelectorAll(selector)].map(image => image.dataset.mediaId),
    HISTORY_IMAGES);
}

async function editResult(page, projectId, source, before, timings) {
  const start = performance.now();
  const deadline = Date.now() + 180000;
  try {
    while (Date.now() < deadline) {
      if (await activityShown(page)) throw new FlowError("unusual_activity", "Flow reported unusual activity.");
      const url = new URL(await page.url());
      if (url.pathname !== `/project/${projectId}/edit/${source}`) {
        return [{ id: await entityId(page, projectId, "edit") }];
      }
      const added = (await historyIds(page)).filter(id => !before.has(id));
      if (added.length > 1) throw new FlowError("ambiguous_result", "Multiple new object edit versions appeared.");
      if (added.length === 1 && new RegExp(`^${ID}$`, "i").test(added[0])) {
        return [{ id: added[0], inline: true }];
      }
      await page.waitForTimeout(1000);
    }
    throw new FlowError("result_timeout", "Flow did not expose the edited image ID.");
  } finally {
    timings.result = Math.round(performance.now() - start) / 1000;
  }
}

async function downloadEdit(page, projectId, source, result, output, settings) {
  const pattern = originalOptionPatternForEdit(settings);
  if (!result.inline) {
    await ready(page, projectId, `/edit/${result.id}`, DOWNLOAD);
    await menuDownload(page, output, pattern);
    return;
  }
  await assertProject(page, projectId, `/edit/${source}`);
  const step = `.editor-history-container .history-step:has(img[data-media-id=${css(result.id)}])`;
  await page.hover(step, { label: "Reveal edited image actions" });
  await menuDownload(page, output, pattern,
    `${step} button[aria-label="下载"], ${step} button[aria-label="Download"]`);
}

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, images, action } = params;
  const source = images[0].id;
  const suffix = `/edit/${source}`;
  if (!params.quote_only) guardSubmission((await loadGate(params.gate, projectId)).state);
  await measure(timings, "project_ready", async () => {
    if ((await page.url()).split(/[?#]/, 1)[0] === projectUrl(projectId) + suffix) {
      await page.reload({ waitUntil: "domcontentloaded" });
    }
    await ready(page, projectId, suffix, DOWNLOAD);
  });
  fields.source_media_id = source;
  fields.action = action;
  const staged = await measure(timings, "attach", async () => {
    await chooseObject(page, params.object_name);
    return setObjectAction(page, params);
  });
  if (!staged) {
    if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
    throw new FlowError("quote_unknown", "Flow did not expose a quote for the selected object control.");
  }
  await measure(timings, "quote", () =>
    readComposerQuote(page, params, fields, values => values.model === "Nano Banana 3" &&
      values.selected.some(label => label === "1K" || label === "2K"), STAGE_SETTINGS));
  if (params.quote_only) return {};
  const before = new Set(await historyIds(page));
  const [result] = await journaledSubmit(params, page, fields, () => editResult(page, projectId, source, before, timings),
    { selector: STAGE_SUBMIT, suffix });
  fields.media_id_kind = result.inline ? "history_asset" : "project_entry";
  await measure(timings, "download", () => downloadEdit(page, projectId, source, result, params.outputs[0], fields.settings));
  return { output: params.outputs[0], outputs: params.outputs, count: 1 };
}

function originalOptionPatternForEdit(settings) {
  const size = settings.find(label => label === "1K" || label === "2K");
  return new RegExp(`(?:^|\\s)${size}\\s+(?:原始大小|Original size)`, "i");
}
