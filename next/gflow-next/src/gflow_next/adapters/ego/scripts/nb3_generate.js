const THOUGHT_LABELS = {
  low: /^(低|Low)$/i,
  medium: /^(中|Medium)$/i,
  high: /^(高|High)$/i,
};

async function imageSettings(page, { aspect, resolution, thinking, count }) {
  await click(page, SETTINGS, "Open image composer settings");
  await choose(page, RADIO, /(?:^|\n)(图片|Image)$/i, "Select image generation mode");
  await applyModel(page, "Nano Banana 3");
  if ((await composerReadback(page))?.aspect !== aspect) {
    await choose(page, `${PANE} button`, /^(宽高比|Aspect ratio)[:：]/i, "Open image aspect ratios");
    await choose(page, MENU_RADIO, new RegExp(`^${aspect}(?:$|\\n)`), "Set image aspect ratio");
  }
  await choose(page, RADIO, exact(resolution), "Set image output resolution");
  if (thinking) await choose(page, RADIO, THOUGHT_LABELS[thinking], "Set image thinking level");
  await choose(page, RADIO, exact(`x${count}`), "Set image output count");
  await page.keyboard.press("Escape");
}

function imageSettingsMatch(values, { aspect, resolution, thinking, count }) {
  return values.model === "Nano Banana 3" && values.aspect === aspect &&
    values.selected.some(label => /(?:^|\n)(图片|Image)$/i.test(label)) &&
    values.selected.includes(`x${count}`) && values.selected.includes(resolution) &&
    (!thinking || values.selected.some(label => THOUGHT_LABELS[thinking].test(label)));
}

// Upscaled modes use a different label and may cost credits.
function originalOptionPattern(resolution) {
  return new RegExp(`(?:^|\\s)${resolution}\\s+(?:原始大小|Original size)`, "i");
}

const INFO = 'button[aria-label="显示资源信息"], button[aria-label="Show asset info"], button[aria-label="Show media info"]';

async function verifyOriginalThinking(page, thinking) {
  await click(page, INFO, "Read actual image thinking level");
  const value = await page.evaluate(() => [...document.querySelectorAll(".metadata-row")]
    .map(row => [...row.children].map(child => child.innerText.trim()))
    .find(([label]) => /^(思考等级|Thinking level)$/i.test(label))?.[1]);
  await page.keyboard.press("Escape");
  if (!value || !THOUGHT_LABELS[thinking].test(value)) {
    throw new FlowError("settings_mismatch", "The completed image does not report the requested thinking level.");
  }
  return value;
}

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, prompt, characters, images } = params;
  if (!params.quote_only) guardSubmission((await loadGate(params.gate, projectId)).state);
  await measure(timings, "project_ready", () => verifyReferences(page, projectId, characters, images));
  const resultOptions = { count: params.count, tag: "flow-image-tile img", route: "edit", timeout: 180000 };
  const before = await resultState(page, resultOptions.tag);
  if (ACTIVITY.test(before.errors)) throw new FlowError("unusual_activity", "Flow is displaying an unusual activity warning.");
  await measure(timings, "attach", async () => {
    await clearPrompt(page);
    await imageSettings(page, params);
    await preparePrompt(page, prompt, characters, images);
    fields.reference_count = characters.length + images.length;
  });
  await measure(timings, "quote", () =>
    readComposerQuote(page, params, fields, values => imageSettingsMatch(values, params)));
  if (params.quote_only) return {};
  const results = await journaledSubmit(params, page, fields, () => findResults(page, projectId, before, timings, resultOptions));
  await measure(timings, "download", async () => {
    for (const [index, result] of results.entries()) {
      await ready(page, projectId, `/edit/${result.id}`, DOWNLOAD);
      if (params.thinking) {
        fields.actual_thinking ??= [];
        fields.actual_thinking.push(await verifyOriginalThinking(page, params.thinking));
      }
      await menuDownload(page, params.outputs[index], originalOptionPattern(params.resolution));
    }
  });
  return { output: params.outputs[0], outputs: params.outputs, count: results.length };
}
