function upscaleQuote(label, resolution) {
  const detail = label.slice(resolution.length).trim();
  const billed = detail.match(/(?:消耗\s*|(?:costs?|uses?)\s*)(\d+)\s*(?:个点数|点|credits?)\s*$/i);
  if (billed) return Number(billed[1]);
  return /^(?:已?高清重塑|超分辨率|Upscal(?:e|ed)|Original size|原始大小|原始尺寸)$/i.test(detail) ? 0 : null;
}

async function operation({ params, page, fields, timings }) {
  const source = params.source;
  const suffix = `/edit/${params.history_parent ?? source}`;
  if (!params.quote_only) guardSubmission((await loadGate(params.gate, params.project_id)).state);
  await ready(page, params.project_id, suffix, DOWNLOAD);
  await selectHistoryVideo(page, params);
  const pattern = new RegExp(`^${params.resolution}(?:$|\\s)`, "i");
  await downloadOption(page, pattern);
  const option = '[role="menuitem"][data-gflow-upscale]';
  const label = await page.evaluate(({ source, flags }) => {
    const items = [...document.querySelectorAll('[role="menuitem"]')];
    const target = items.find(node => node.checkVisibility() && new RegExp(source, flags).test(node.innerText.trim()));
    for (const item of items) item.toggleAttribute("data-gflow-upscale", item === target);
    return target?.innerText.trim();
  }, { source: pattern.source, flags: pattern.flags });
  fields.credits = label ? upscaleQuote(label, params.resolution) : null;
  fields.resolution = params.resolution;
  if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
  if (fields.credits === null) throw new FlowError("quote_unknown", "Flow did not expose a recognized upscale price.");
  if (params.quote_only) {
    await page.keyboard.press("Escape");
    return {};
  }
  await measure(timings, "download", () => journaledSubmit(params, page, fields, async () => [{ id: source }], {
    selector: option, suffix,
    dispatch: () => saveDownload(page, option, params.outputs[0], 330000),
  }));
  return { output: params.outputs[0], outputs: params.outputs, count: 1 };
}
