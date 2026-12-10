const ADD_MEMORY = "flow-memory-section > button.add-new-button";

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, change } = params;
  await measure(timings, "project_ready", () => ready(page, projectId));
  const names = [];
  for (const id of change.media_ids) names.push(await mediaTitle(page, projectId, id));
  await ready(page, projectId);
  await startRpcCapture(page);
  try {
    const cards = await measure(timings, "open_settings", async () => {
      await openAgentSettings(page);
      return readMemories(page);
    });
    if (!cards) throw new FlowError("memory_ids", "Flow did not return the project memory list.");
    await editMemory(page, change, names, cards, timings);
    // Re-entering agent mode makes Flow send the stored memory list again: that is the readback.
    const after = await measure(timings, "readback", async () => {
      await leaveAgentMode(page);
      await rpcPayloads(page, "Kcr7Ub");
      await openAgentSettings(page);
      const rows = await readMemories(page);
      const matches = (rows ?? []).filter(card => change.entity_id ? card.id === change.entity_id : card.name === change.name);
      return matches.length === 1 ? matches[0] : null;
    });
    if (!after?.id || after.name !== change.name || after.description !== (change.description ?? "") ||
        after.enabled !== Boolean(change.enabled)) {
      throw new FlowError("memory_readback", "Flow did not confirm the requested memory fields.");
    }
    fields.entity_id = after.id;
    const { id, name, description, enabled } = after;
    return { entity_id: id, entity: { id, name, description, enabled, media_ids: change.media_ids } };
  } finally {
    await stopRpcCapture(page);
    await leaveAgentMode(page);
  }
}

async function editMemory(page, change, names, cards, timings) {
  let current;
  if (change.entity_id) {
    current = cards.find(card => card.id === change.entity_id);
    if (!current) throw new FlowError("memory_missing", "The bound Flow memory is not present.");
  } else {
    if (cards.some(card => card.name === change.name)) {
      throw new FlowError("memory_conflict", "An unbound Flow memory already has this title.");
    }
    const isBlank = card => !card.name && !card.description;
    // "Add new" stores an empty memory at once; an earlier interrupted create leaves exactly such a card.
    let blanks = cards.filter(isBlank);
    if (!blanks.length) {
      await rpcPayloads(page, "Kcr7Ub");
      await click(page, ADD_MEMORY, "Create project style memory");
      await awaitRpc(page, "Kcr7Ub");
      await page.waitForFunction(({ cards, title }) => [...document.querySelectorAll(cards)]
        .some(card => card.querySelector(title)?.value === ""), { cards: MEMORY_CARD, title: MEMORY_TITLE },
      { timeout: 8000 });
      blanks = (await memoryCards(page)).filter(isBlank);
    }
    if (blanks.length !== 1) throw new FlowError("memory_missing", "Could not identify the new Flow memory card.");
    current = blanks[0];
  }
  // Locate by live title before every field interaction; saving may replace the card DOM.
  const at = suffix => `${MEMORY_CARD}[data-gflow-target] ${suffix}`;
  const expectTitle = async name => {
    await page.waitForFunction(({ cards, title, name }) => [...document.querySelectorAll(cards)]
      .filter(card => card.querySelector(title)?.value === name).length === 1,
    { cards: MEMORY_CARD, title: MEMORY_TITLE, name }, { timeout: 8000 }).catch(() => {
      throw new FlowError("memory_target_lost", "The Flow memory card could not be uniquely matched by title.");
    });
    await page.evaluate(({ cards, title, name }) => [...document.querySelectorAll(cards)]
      .forEach(card => card.toggleAttribute("data-gflow-target", card.querySelector(title)?.value === name)),
    { cards: MEMORY_CARD, title: MEMORY_TITLE, name });
  };
  const toggle = at(MEMORY_SWITCH);
  // Each field is written by its own Kcr7Ub call; wait for it so the next edit cannot race a refresh.
  const save = async (action) => {
    await rpcPayloads(page, "Kcr7Ub");
    await action();
    await awaitRpc(page, "Kcr7Ub");
  };
  await measure(timings, "attach", async () => {
    await expectTitle(current.name);
    if (current.name !== change.name) {
      await save(() => replaceText(page, at(MEMORY_TITLE), change.name, "Tab"));
    }
    await expectTitle(change.name);
    if (current.description !== (change.description ?? "")) {
      const expand = at('button.card-footer[aria-expanded="false"]');
      if (await page.evaluate(selector => Boolean(document.querySelector(selector)), expand)) {
        await click(page, expand, "Expand memory description");
      }
      await wait(page, at(MEMORY_DESCRIPTION));
      await expectTitle(change.name);
      await save(() => replaceText(page, at(MEMORY_DESCRIPTION), change.description ?? "", "Tab"));
    }
    for (const name of names) {
      await expectTitle(change.name);
      await click(page, at("button.add-reference-button"), "Open style memory references");
      await save(() => mediaPickerChoose(page, name));
    }
    await expectTitle(change.name);
    const enabled = await page.evaluate(selector => document.querySelector(selector)?.getAttribute("aria-checked"),
      toggle);
    if (!["true", "false"].includes(enabled)) throw new FlowError("memory_switch", "Flow memory switch state is missing.");
    if ((enabled === "true") !== Boolean(change.enabled)) {
      await save(() => click(page, toggle, change.enabled ? "Enable project style memory" : "Disable project style memory"));
    }
  });
}
