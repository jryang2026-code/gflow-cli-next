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
  await rpcPayloads(page, "O2COMe");
  await click(page, `${row} button.rename-confirm-button`, "Confirm collection display name");
  await awaitRpc(page, "O2COMe");
  await page.waitForFunction(({ row, name }) =>
    document.querySelector(`${row} .item-label`)?.textContent.trim() === name, { row, name }, { timeout: 8000 });
}

// Flow lists a new collection only after a short delay, so a reload right after creating it can omit the row.
async function waitForNavRow(page, projectId, id) {
  const row = `mat-nav-list [data-item-id=${css(id)}]`;
  for (let attempt = 0; attempt < 5; attempt++) {
    const present = await page.waitForSelector(row, { state: "visible", timeout: attempt ? 6000 : 2000 })
      .then(() => true, () => false);
    if (present) return row;
    await page.goto(projectUrl(projectId));
    await ready(page, projectId);
  }
  throw new FlowError("collection_id", "The Flow collection did not appear in the library list.");
}

async function filedSoon(page, projectId, id, name, rounds = 5) {
  for (let round = 0; round < rounds; round++) {
    const view = await collectionView(page, projectId, id, { fresh: true });
    if (view.rows.some(row => row.kind === "image" && row.name === name)) return true;
    await page.waitForTimeout(2000);
  }
  return false;
}

async function operation(context) {
  await startRpcCapture(context.page);
  try {
    return await upsert(context);
  } finally {
    await stopRpcCapture(context.page);
  }
}

async function upsert({ params, page, timings, fields }) {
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
    fields.entity_id = id;
    // Renaming before the create RPC lands makes Flow drop the row from the list.
    await awaitStored(page, id);
  } else if (!before.some(row => row.id === id)) {
    throw new FlowError("collection_id", "The bound Flow collection is not present.");
  }
  fields.entity_id = id;
  if (before.find(row => row.id === id)?.name !== change.name) await renameCollection(page, id, change.name);
  let found = await collectionView(page, projectId, id, { fresh: true });
  await measure(timings, "attach", async () => {
    for (const name of names.values()) {
      if (found.rows.some(row => row.kind === "image" && row.name === name)) continue;
      // A vanished root tile is not proof of filing: the virtual grid unmounts tiles it scrolls past
      // (L1: four of six drags "succeeded" that way). Confirm in the collection itself and retry.
      for (let attempt = 0; ; attempt++) {
        await allMedia(page, projectId);
        const media = `${GRID}[aria-label=${css(name)}]`;
        const collection = await waitForNavRow(page, projectId, id);
        // Collections are folders: dragging from another collection would silently move it out of there.
        if (!(await scrollGrid(page, "find", media)).found) {
          // After a drag the collection list lags the root grid; a moved item is not "filed elsewhere".
          if (attempt && await filedSoon(page, projectId, id, name)) break;
          throw new FlowError("media_filed", "The reference is already filed in another Flow collection.");
        }
        await page.dragAndDrop(media, collection, { label: "Put reference in collection" });
        await page.waitForTimeout(1500);
        found = await collectionView(page, projectId, id, { fresh: true });
        if (found.rows.some(row => row.kind === "image" && row.name === name)) break;
        if (attempt >= 2) throw new FlowError("collection_readback", `Flow did not file ${name} in the collection.`);
      }
    }
  });
  const wanted = [...names.values()];
  const filed = view => new Set(view.rows.filter(row => row.kind === "image").map(row => row.name));
  found = await measure(timings, "readback", async () => {
    let view = await collectionView(page, projectId, id, { fresh: true });
    for (let round = 0; round < 4 && wanted.some(name => !filed(view).has(name)); round++) {
      await page.waitForTimeout(1500);
      view = await collectionView(page, projectId, id, { fresh: true });
    }
    return view;
  });
  const existing = filed(found);
  if (wanted.some(name => !existing.has(name))) {
    throw new FlowError("collection_readback", "Flow did not retain the requested collection references.");
  }
  const verifiedIds = [...names.keys()];
  const knownNames = new Set(names.values());
  for (const name of existing) {
    if (knownNames.has(name)) continue;
    verifiedIds.push(await openTile(page, projectId, name, "image"));
    await collectionView(page, projectId, id, { fresh: true });
  }
  return { entity_id: id, entity: { id, name: change.name, media_ids: verifiedIds } };
}
