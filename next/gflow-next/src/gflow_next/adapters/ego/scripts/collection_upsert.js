const CREATE_COLLECTION = 'button[aria-label="创建集合"], button[aria-label="Create collection"]';

async function collectionRows(page) {
  return page.evaluate(() => [...document.querySelectorAll("mat-nav-list [data-item-id]")]
    .map(e => ({ id: e.dataset.itemId, name: e.querySelector(".item-label")?.textContent.trim() ?? null })));
}

async function renameCollection(page, id, name) {
  const row = `mat-nav-list [data-item-id=${css(id)}]`;
  const editor = `${row} input`;
  if (!await page.evaluate(selector => Boolean(document.querySelector(selector)), editor)) {
    await page.click(`${row} button`, { button: "right", label: "Open collection rename menu" });
    await choose(page, '[role="menuitem"]', /(?:^|\n)(重命名|Rename)$/i, "Rename the bound collection");
  }
  await replaceText(page, editor, name);
  await click(page, `${row} button.rename-confirm-button`, "Confirm collection display name");
  await page.waitForFunction(({ row, name }) =>
    document.querySelector(`${row} .item-label`)?.textContent.trim() === name, { row, name }, { timeout: 8000 });
}

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, change } = params;
  const names = new Map();
  await measure(timings, "project_ready", async () => {
    for (const id of change.media_ids) names.set(id, await mediaTitle(page, projectId, id));
    await allMedia(page, projectId);
  });
  let id = change.entity_id;
  const before = await collectionRows(page);
  if (!id) {
    if (before.some(row => row.name === change.name)) {
      throw new FlowError("collection_conflict", "An unbound Flow collection already has this name.");
    }
    await click(page, CREATE_COLLECTION, "Create project reference collection");
    await page.waitForFunction(before => [...document.querySelectorAll("mat-nav-list [data-item-id]")]
      .some(e => !before.includes(e.dataset.itemId)), before.map(row => row.id), { timeout: 8000 });
    const created = (await collectionRows(page)).filter(row => !before.some(old => old.id === row.id));
    if (created.length !== 1) throw new FlowError("collection_id", "Could not verify the new collection ID.");
    id = created[0].id;
  } else if (!before.some(row => row.id === id)) {
    throw new FlowError("collection_id", "The bound Flow collection is not present.");
  }
  fields.entity_id = id;
  if (before.find(row => row.id === id)?.name !== change.name) await renameCollection(page, id, change.name);
  let found = await collectionView(page, projectId, id);
  await measure(timings, "attach", async () => {
    for (const name of names.values()) {
      if (found.rows.some(row => row.kind === "image" && row.name === name)) continue;
      await allMedia(page, projectId);
      const media = `${GRID}[aria-label=${css(name)}]`;
      const collection = `mat-nav-list [data-item-id=${css(id)}]`;
      await wait(page, media);
      await page.dragAndDrop(media, collection, { label: "Put reference in collection" });
      found = await collectionView(page, projectId, id);
      await waitForTile(page, name, "flow-image-tile img", 8000);
    }
  });
  found = await collectionView(page, projectId, id);
  const existing = new Set(found.rows.filter(row => row.kind === "image").map(row => row.name));
  if ([...names.values()].some(name => !existing.has(name))) {
    throw new FlowError("collection_readback", "Flow did not retain the requested collection references.");
  }
  const verifiedIds = [...names.keys()];
  const knownNames = new Set(names.values());
  for (const name of existing) {
    if (knownNames.has(name)) continue;
    verifiedIds.push(await openTile(page, projectId, name, "image"));
    await collectionView(page, projectId, id);
  }
  return { entity_id: id, entity: { id, name: change.name, media_ids: verifiedIds } };
}
