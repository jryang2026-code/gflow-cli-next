const AGENT = 'button[aria-label="Flow 智能体"], button[aria-label="Flow Agent"]';

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, change } = params;
  await measure(timings, "project_ready", () => ready(page, projectId));
  const names = [];
  for (const id of change.media_ids) names.push(await mediaTitle(page, projectId, id));
  await ready(page, projectId);
  await wait(page, AGENT);
  const classic = await page.evaluate(selector => document.querySelector(selector)?.innerText.includes("spark_off"), AGENT);
  if (classic) await click(page, AGENT, "Enter Flow agent mode");
  try {
    return await saveMemory(page, change, names, fields, timings);
  } finally {
    if (classic) {
      const back = await select(page, "button", /^(返回|Back)$/i).catch(() => null);
      if (back) await click(page, back, "Close Flow agent settings");
      await click(page, AGENT, "Restore previous composer mode");
    }
  }
}

async function saveMemory(page, change, names, fields, timings) {
  const settings = await select(page, "button", /^(智能体设置|Agent settings)$/i);
  await click(page, settings, "Open project agent settings");
  const cardSelector = "flow-instruction-card-editor";
  let cards = await memoryCards(page, cardSelector);
  let current = cards.find(card => card.id === change.entity_id);
  if (!change.entity_id) {
    if (cards.some(card => card.name === change.name)) {
      throw new FlowError("memory_conflict", "An unbound Flow memory already has this title.");
    }
    await choose(page, "button", /(?:^|\n)(新增|Add new)$/i, "Create project style memory");
    await page.waitForFunction(({ selector, count }) => document.querySelectorAll(selector).length > count,
      { selector: cardSelector, count: cards.length }, { timeout: 6000 });
    cards = await memoryCards(page, cardSelector);
    current = cards.at(-1);
  }
  if (!current) throw new FlowError("memory_missing", "The requested Flow memory is not visible.");
  const root = `css=${cardSelector} >> nth=${current.index}`;
  fields.entity_id = current.id;
  const selectorAt = (suffix) => `css=${cardSelector}:nth-of-type(${current.index + 1}) ${suffix}`;
  const toggle = selectorAt('[role="switch"]');
  if (current.enabled && !change.enabled) await click(page, toggle, "Disable style memory by default");
  const title = selectorAt("input");
  const description = selectorAt("textarea");
  if (current.name !== change.name) await replaceText(page, title, change.name, "Tab");
  if (current.description !== change.description) await replaceText(page, description, change.description ?? "", "Tab");
  await measure(timings, "attach", async () => {
    for (const name of names) {
      const add = await select(page, `${cardSelector}:nth-of-type(${current.index + 1}) button`,
        /(?:^|\n)(添加参考|Add reference)$/i);
      await click(page, add, "Open style memory references");
      await mediaPickerChoose(page, name);
    }
  });
  if (!current.enabled && change.enabled) await click(page, toggle, "Enable project style memory");
  const after = (await memoryCards(page, cardSelector))[current.index];
  if (!after || after.name !== change.name || after.description !== change.description ||
      after.enabled !== Boolean(change.enabled)) {
    throw new FlowError("memory_readback", "Flow did not retain the requested memory fields.");
  }
  return { entity_id: after.id, entity: { ...after, media_ids: change.media_ids } };
}

async function memoryCards(page, selector) {
  return page.evaluate(selector => [...document.querySelectorAll(selector)].map((card, index) => ({
    id: card.getAttribute("data-id") ?? null,
    index,
    name: card.querySelector("input")?.value ?? "",
    description: card.querySelector("textarea")?.value ?? "",
    enabled: card.querySelector('[role="switch"]')?.getAttribute("aria-checked") === "true",
  })), selector);
}
