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
      await page.waitForTimeout(800);
      blanks = (await memoryCards(page)).filter(isBlank);
    }
    if (blanks.length !== 1) throw new FlowError("memory_missing", "Could not identify the new Flow memory card.");
    current = blanks[0];
  }
  // Saving re-renders the list, so the target is pinned to its element and re-found by title if replaced.
  const pin = (index) => page.evaluate(({ selector, index }) => document.querySelectorAll(selector)
    .forEach((card, position) => card.toggleAttribute("data-gflow-target", position === index)),
  { selector: MEMORY_CARD, index });
  await pin(current.index);
  const at = (suffix) => `${MEMORY_CARD}[data-gflow-target] ${suffix}`;
  const expectTitle = async (title) => {
    for (let round = 0; round < 12; round++) {
      if (round) await page.waitForTimeout(300);
      const seen = await page.evaluate(selector => document.querySelector(selector)?.value ?? null, at("input.card-title"));
      if (seen === title) return;
      // A refresh may rebuild or reuse the card elements; follow the card by its (unique) title.
      const same = title ? (await memoryCards(page)).filter(card => card.name === title) : [];
      if (same.length === 1) await pin(same[0].index);
    }
    throw new FlowError("memory_target_lost", "The Flow memory card being edited changed.");
  };
  const toggle = at('button[role="switch"]');
  // Each field is written by its own Kcr7Ub call; wait for it so the next edit cannot race a refresh.
  const save = async (action) => {
    await rpcPayloads(page, "Kcr7Ub");
    await action();
    await awaitRpc(page, "Kcr7Ub");
  };
  await measure(timings, "attach", async () => {
    await expectTitle(current.name);
    if (current.enabled && !change.enabled) await save(() => click(page, toggle, "Disable style memory by default"));
    if (current.name !== change.name) await save(() => replaceText(page, at("input.card-title"), change.name, "Tab"));
    await expectTitle(change.name);
    if (current.description !== (change.description ?? "")) {
      const expand = at('button.card-footer[aria-expanded="false"]');
      if (await page.evaluate(selector => Boolean(document.querySelector(selector)), expand)) {
        await click(page, expand, "Expand memory description");
      }
      await wait(page, at("textarea.card-description"));
      await expectTitle(change.name);
      await save(() => replaceText(page, at("textarea.card-description"), change.description ?? "", "Tab"));
    }
    for (const name of names) {
      await expectTitle(change.name);
      await click(page, at("button.add-reference-button"), "Open style memory references");
      await save(() => mediaPickerChoose(page, name));
    }
    await expectTitle(change.name);
    if (!current.enabled && change.enabled) await save(() => click(page, toggle, "Enable project style memory"));
  });
}
