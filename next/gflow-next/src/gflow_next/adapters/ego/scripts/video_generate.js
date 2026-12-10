const LP_MODEL = "Veo 3.1 - Lite [Lower Priority]";
const MODE_LABELS = {
  frames: /(?:^|\n)(帧|Frames?)$/i,
  ingredients: /(?:^|\n)(素材|Ingredients)$/i,
};
const SWAP = 'flow-prompt-box button[aria-label="交换第一帧和最后一帧"], flow-prompt-box button[aria-label="Swap first and last frame"], flow-prompt-box button[aria-label="Swap first and last frames"]';
const VIDEO_PREVIEW = ["flow-video-tile img", "flow-video-tile video"];

function durationPattern(duration) {
  return new RegExp(`^${duration}\\s*(?:秒|s|sec(?:onds?)?)(?:$|\\n)`, "i");
}

// Key presses that move the slider from its position to `duration` seconds, or null when out of range.
// The shown seconds and the position differ by a fixed offset (3 s at position 0).
function sliderSteps(bounds, shown, duration) {
  if (!Number.isFinite(shown) || !bounds.step) return null;
  const target = bounds.value + (duration - shown) / bounds.step;
  if (!Number.isInteger(target) || target < bounds.min || target > bounds.max) return null;
  return target - bounds.value;
}

async function videoSettings(page, params) {
  await click(page, SETTINGS, "Open Flow video settings");
  await choose(page, RADIO, /(?:^|\n)(视频|Video)$/i, "Select video generation mode");
  await choose(page, RADIO, MODE_LABELS[params.mode], "Select video input mode");
  await applyModel(page, params.model);
  await choose(page, RADIO, new RegExp(`(?:^|\\n)${params.aspect}$`), "Set video aspect ratio");
  if (params.model === "Omni 1.2 Flash") {
    // Omni exposes a duration slider; the two fixed-duration Veo models expose radios.
    await choose(page, RADIO, new RegExp(`^${params.resolution}(?:$|\\n)`), "Set Omni video resolution");
    const slider = `${PANE} input[aria-label="时长"], ${PANE} input[aria-label="Duration"]`;
    const readSlider = () => page.evaluate(({ selector, pane }) => {
      const input = document.querySelector(selector);
      return input && { min: Number(input.min), max: Number(input.max), step: Number(input.step),
        value: Number(input.value), text: document.querySelector(pane)?.innerText ?? "" };
    }, { selector: slider, pane: PANE });
    const bounds = await readSlider();
    const steps = bounds && sliderSteps(bounds, shownSeconds(bounds.text), params.duration);
    if (steps === null || steps === undefined) {
      throw new FlowError("settings_mismatch", "Omni does not expose the requested duration.");
    }
    await page.focus(slider);
    for (let index = 0; index < Math.abs(steps); index++) {
      await page.keyboard.press(steps < 0 ? "ArrowLeft" : "ArrowRight");
    }
    if (shownSeconds((await readSlider())?.text) !== params.duration) {
      throw new FlowError("settings_mismatch", "Omni did not show the requested duration.");
    }
  } else {
    await choose(page, RADIO, durationPattern(params.duration), "Set Veo video duration");
  }
  await choose(page, RADIO, exact(`x${params.count}`), "Set video output count");
  await page.keyboard.press("Escape");
}

function videoSettingsMatch(values, params) {
  return values.model === params.model &&
    values.selected.some(label => /(?:^|\n)(视频|Video)$/i.test(label)) &&
    values.selected.some(label => MODE_LABELS[params.mode].test(label)) &&
    values.selected.some(label => label.split("\n").at(-1) === params.aspect) &&
    values.selected.includes(`x${params.count}`) &&
    (params.model === "Omni 1.2 Flash"
      ? values.duration === params.duration && values.selected.some(label => label.split("\n")[0] === params.resolution)
      : values.selected.some(label => durationPattern(params.duration).test(label)));
}

async function frameChips(page) {
  return page.evaluate(() => {
    const box = document.querySelector("flow-prompt-box");
    return [...box.querySelectorAll("flow-image-ingredient-chip")].map(chip => {
      const image = chip.querySelector("img");
      return image?.getAttribute("src") || chip.querySelector(".chip-image-wrapper")?.getAttribute("style") || "";
    });
  });
}

async function attachFrames(page, images, swap) {
  const frameOptions = [/^(开始|Start(?: frame)?|First frame)$/i, /^(结束|End(?: frame)?|Last frame)$/i];
  for (const [index, image] of images.entries()) {
    await choose(page, "flow-prompt-box button.empty-chip", frameOptions[index], "Open video frame picker");
    await mediaPickerChoose(page, image.name, true, image.thumbnail);
  }
  await page.waitForFunction(expected => {
    const chips = [...document.querySelectorAll("flow-prompt-box flow-image-ingredient-chip")];
    return chips.length === expected && chips.every(chip => Boolean(chip.querySelector("img[src]")));
  }, images.length, { timeout: 8000 });
  if (swap) {
    const before = await frameChips(page);
    await click(page, SWAP, "Swap first and last frames");
    await page.waitForFunction(expected => {
      const thumbnails = [...document.querySelectorAll("flow-prompt-box flow-image-ingredient-chip img")];
      return thumbnails.length === 2 && thumbnails.every((image, index) => image.getAttribute("src") === expected[index]);
    }, [...before].reverse(), { timeout: 6000 }).catch(() => {
      throw new FlowError("frames_mismatch", "Flow did not reverse the attached frames.");
    });
  }
}

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, prompt, characters, images } = params;
  if (!params.quote_only && ![LP_MODEL, "Omni 1.2 Flash"].includes(params.model)) {
    throw new FlowError("model_not_allowed", "Only Omni and Lower Priority Veo permit video submission.");
  }
  if (!params.quote_only) guardSubmission((await loadGate(params.gate, projectId)).state);
  await measure(timings, "project_ready", () => verifyReferences(page, projectId, characters, images));
  const resultOptions = { count: params.count, tag: VIDEO_PREVIEW, route: "edit", timeout: 600000 };
  const before = await resultState(page, resultOptions.tag);
  if (ACTIVITY.test(before.errors)) throw new FlowError("unusual_activity", "Flow is displaying an unusual activity warning.");
  await measure(timings, "attach", async () => {
    await clearPrompt(page);
    await videoSettings(page, params);
    await preparePrompt(page, prompt, characters, params.mode === "frames" ? [] : images);
    if (params.mode === "frames") {
      await attachFrames(page, images, params.swap);
      fields.frame_media_ids = (params.swap ? [...images].reverse() : images).map(image => image.id);
    }
  });
  await measure(timings, "quote", () =>
    readComposerQuote(page, params, fields, values => videoSettingsMatch(values, params)));
  if (params.quote_only) {
    const availability = await submitAvailable(page);
    return { submit_enabled: availability.enabled, submit_disabled_reason: availability.reason };
  }
  const results = await journaledSubmit(params, page, fields, () => findResults(page, projectId, before, timings, resultOptions));
  await measure(timings, "download", async () => {
    for (const [index, result] of results.entries()) {
      await ready(page, projectId, `/edit/${result.id}`, DOWNLOAD);
      await menuDownload(page, params.outputs[index], new RegExp(`(?:^|\\s)${params.resolution}\\s+(?:原始尺寸|原始大小|Original size|原始分辨率|Original resolution)`, "i"));
    }
  });
  return { output: params.outputs[0], outputs: params.outputs, count: results.length };
}
