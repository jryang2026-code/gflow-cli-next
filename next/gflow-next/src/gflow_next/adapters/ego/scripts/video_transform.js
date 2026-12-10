const VIDEO_BOX = "flow-edit-video-prompt-box";
const VIDEO_EDITOR = `${VIDEO_BOX} .ProseMirror[contenteditable="true"]`;
const VIDEO_GO = `${VIDEO_BOX} button.generate-icon-button`;
const VIDEO_SETTINGS = `${VIDEO_BOX} button.settings-trigger-button`;
const EXTEND_RANGE = 'input[aria-label="延续镜头时长"], input[aria-label="Extend duration"], input[aria-label="Extend shot duration"]';
const EXTEND_EXIT = `${VIDEO_BOX} button.extend-mode-chip`;
const EDIT_CREDIT = ".cdk-overlay-pane flow-credit-cost-label";
async function setExtension(page, seconds) {
  await click(page, 'button[aria-label="添加片段"], button[aria-label="Add clip"]', "Open Flow timeline actions");
  await choose(page, '[role="menuitem"]', /(?:^|\n)(延续镜头|Extend(?: shot)?)$/i, "Prepare extension on timeline");
  await wait(page, EXTEND_EXIT);
  await click(page, VIDEO_SETTINGS, "Open extension duration settings");
  await page.waitForFunction(selector => Boolean(document.querySelector(selector)), EXTEND_RANGE, { timeout: 8000 });
  const shown = () => page.evaluate(selector => Number(document.querySelector(selector)?.getAttribute("aria-valuetext")),
    EXTEND_RANGE);
  const before = await shown();
  if (!Number.isInteger(before) || before < 3 || before > 10) {
    throw new FlowError("settings_mismatch", "Flow did not expose the extension duration.");
  }
  await page.focus(EXTEND_RANGE);
  for (let i = 0; i < Math.abs(seconds - before); i++) {
    await page.keyboard.press(seconds < before ? "ArrowLeft" : "ArrowRight");
  }
  const values = await page.evaluate(({ range, credit }) => {
    const slider = document.querySelector(range);
    const text = slider?.closest(".duration-slider-section")?.innerText;
    return { text, quote: [...document.querySelectorAll(credit)].find(node => node.checkVisibility())?.innerText };
  }, { range: EXTEND_RANGE, credit: EDIT_CREDIT });
  if (await shown() !== seconds || !new RegExp(`^${seconds}\\s*(?:秒|s|sec(?:onds?)?)$`, "im").test(values.text ?? "")) {
    throw new FlowError("settings_mismatch", "Flow did not retain the requested extension duration.");
  }
  return quoteAmount(values.quote);
}

async function transformedVideo(page, params, before) {
  const deadline = Date.now() + 420000;
  while (Date.now() < deadline) {
    if (await activityShown(page)) throw new FlowError("unusual_activity", "Flow reported unusual activity.");
    const current = new URL(await page.url()).pathname;
    const sourcePath = `/project/${params.project_id}/edit/${params.history_parent ?? params.source}`;
    const state = await videoEditorState(page);
    if (state.id && state.id !== before.id && state.duration &&
        Math.abs(state.duration - params.result_duration) < 0.45) {
      if (current !== sourcePath) return [{ id: await entityId(page, params.project_id, "edit") }];
      const newThumbnails = state.thumbnails.filter(url => !before.thumbnails.includes(url));
      if (newThumbnails.length === 1) return [{ id: state.id, history_key: historyKey(newThumbnails[0]) }];
      if (newThumbnails.length > 1) throw new FlowError("ambiguous_result", "More than one new video appeared.");
    }
    await page.waitForTimeout(1000);
  }
  throw new FlowError("result_timeout", "Flow did not expose a verified edited video.");
}

async function operation({ params, page, fields, timings }) {
  const project = params.project_id;
  const parent = params.history_parent ?? params.source;
  const suffix = `/edit/${parent}`;
  if (!params.quote_only) guardSubmission((await loadGate(params.gate, project)).state);
  if ((await page.url()).split(/[?#]/, 1)[0] === projectUrl(project) + suffix) {
    await page.reload({ waitUntil: "domcontentloaded" });
  }
  await ready(page, project, suffix, DOWNLOAD);
  await selectHistoryVideo(page, params);
  await wait(page, VIDEO_EDITOR, 15000);
  if (!(await page.evaluate(selector => document.querySelector(selector)?.innerText.includes("Omni 1.2 Flash"),
    VIDEO_BOX))) {
    throw new FlowError("settings_mismatch", "The video editor must use Omni 1.2 Flash.");
  }
  await page.waitForFunction(selector => Number.isFinite(document.querySelector(selector)?.duration),
    ACTIVE_VIDEO, { timeout: 12000 });
  const before = await videoEditorState(page);
  const measured = Math.round(before.duration);
  if (!before.id || measured !== params.source_duration) {
    throw new FlowError("settings_mismatch", "Flow did not retain the expected source media duration.");
  }
  if (params.extend_seconds) {
    fields.credits = await setExtension(page, params.extend_seconds);
    if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
    await page.keyboard.press("Escape");
  }
  await replaceText(page, VIDEO_EDITOR, params.prompt);
  if (!params.extend_seconds) {
    await page.hover(VIDEO_GO, { label: "Read video editing quote" });
    await wait(page, EDIT_CREDIT, 8000);
    fields.credits = quoteAmount(await page.evaluate(selector => [...document.querySelectorAll(selector)]
      .find(node => node.checkVisibility())?.innerText, EDIT_CREDIT));
    if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
  }
  fields.model = "Omni 1.2 Flash";
  fields.result_duration = params.result_duration;
  if (fields.credits === null) throw new FlowError("quote_unknown", "Flow did not expose a numeric video editor quote.");
  if (params.quote_only) return {};
  const [result] = await journaledSubmit(params, page, fields,
    () => transformedVideo(page, params, before), { selector: VIDEO_GO, suffix });
  fields.media_id_kind = result.history_key ? "history_asset" : "project_entry";
  if (result.history_key) {
    fields.history_parent = parent;
    fields.history_key = result.history_key;
  }
  await menuDownload(page, params.outputs[0], /^720p\s+(?:原始尺寸|原始大小|Original size|Original resolution)/i);
  return { output: params.outputs[0], outputs: params.outputs, count: 1 };
}
