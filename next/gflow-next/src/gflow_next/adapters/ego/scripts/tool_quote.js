const TOOL_INFO = {
  "image-extract": {
    name: "Image Extract",
    control: 'button[aria-label="How to use Image Extract"]',
  },
  "shot-explorer": {
    name: "Shot Explorer",
    control: 'loc=role:button[name="grid_view SELECT IMAGE"]',
  },
  "sticker-maker": {
    name: "Sticker Maker",
    control: 'button[aria-label="How to use Sticker Maker"]',
  },
};

function templateQuote(snapshot) {
  const lines = snapshot.split("\n").map(line => line.trim().match(/^text "([^"]+)"$/)?.[1]).filter(Boolean);
  const values = lines.flatMap((line, i) => {
    const single = quoteAmount(line);
    if (single !== null) return [single];
    if (!/^(生成将消耗|(?:Generating|Generation) will (?:use|cost))$/i.test(line)) return [];
    const split = quoteAmount(`${line} ${lines[i + 1] ?? ""}`);
    return split === null ? [] : [split];
  });
  return values.length === 1 ? values[0] : null;
}

async function openTool(page, projectId, name) {
  await ready(page, projectId);
  const link = `a[aria-label=${css(name)}][href^="/project/${projectId}/tool/"]`;
  if (await page.evaluate(selector => Boolean(document.querySelector(selector)?.checkVisibility()), link)) {
    await click(page, link, "Open existing Flow tool");
  } else {
    await click(page, `a[href="/project/${projectId}/tools"]`, "Open project tool library");
    await choose(page, 'button[role="radio"]', /^(模板|Templates)$/i, "Show Flow tool templates");
    await assertProject(page, projectId, "/tools");
    await click(page, `img.applet-preview-image[alt=${css(name)}]`, "Open requested Flow template");
  }
  await page.waitForURL(`**/project/${projectId}/tool/*`, { timeout: 10000 });
  return entityId(page, projectId, "tool");
}

async function operation({ params, page, timings, fields }) {
  const info = TOOL_INFO[params.tool];
  if (!info) throw new FlowError("invalid_tool", "Unknown Flow tool template.");
  fields.tool = params.tool;
  const id = await measure(timings, "tool_open", () => openTool(page, params.project_id, info.name));
  fields.tool_id = id;
  const loaded = await measure(timings, "tool_load", async () =>
    wait(page, info.control, 18000).then(() => true, () => false));
  if (loaded) fields.tool_id = await entityId(page, params.project_id, "tool");
  if (loaded && params.tool === "sticker-maker") {
    const prompt = 'loc=role:button[name*="Write a Prompt"]';
    if (await wait(page, prompt, 1000).then(() => true, () => false)) {
      await click(page, prompt, "Open sticker prompt draft");
    }
  }
  const snapshot = await page.snapshot({ scope: "full_page" });
  if (params.quote_screenshot) await page.screenshot({ path: params.quote_screenshot });
  if (!loaded) return { available: false, quote_state: "unavailable" };
  fields.credits = templateQuote(snapshot);
  return { available: true, quote_state: fields.credits === null ? "unknown" : "quoted" };
}
