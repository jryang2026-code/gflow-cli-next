async function operation({ params, page, timings }) {
  const projectId = params.project_id;
  await measure(timings, "project_ready", () => ready(page, projectId));
  const partial = { image: false, character: false, collection: false, style_memory: false };
  const images = [];
  const characters = [];
  const collections = await page.evaluate(() => [...document.querySelectorAll("mat-nav-list li [data-item-id]")]
    .map(row => ({ id: row.dataset.itemId, name: row.querySelector(".item-label")?.textContent.trim() }))
    .filter(row => row.name));
  const grid = await measure(timings, "scan", () => scanGrid(page));
  if (grid.partial) partial.image = partial.character = true;
  const unique = (rows, row) => rows.filter(other => other.kind === row.kind && other.name === row.name).length === 1;
  await measure(timings, "entities", async () => {
    for (const row of grid.rows) {
      if (row.kind === "image" && params.include_images === false) {
        // Sync needs characters, collections and memories only. A production project holds hundreds of
        // root-grid images, and opening each one exceeded the 360 s round (L1, resident project).
        partial.image = true;
        continue;
      }
      if (!unique(grid.rows, row)) {
        partial[row.kind] = true;
        continue;
      }
      const id = await openTile(page, projectId, row.name, row.kind);
      if (row.kind === "image") {
        images.push({ id, name: row.name, collection_id: null });
      } else {
        const { description, voice } = await characterRecord(page);
        characters.push({ id, name: row.name, description, voice });
      }
      await ready(page, projectId);
    }
  });
  // Collections behave like folders: filed media leave the root grid and are listed only here.
  await measure(timings, "collections", async () => {
    for (const row of collections) {
      let view = await collectionView(page, projectId, row.id);
      row.media_ids = [];
      row.partial = view.partial;
      for (const item of view.rows) {
        if (item.kind !== "image" || !unique(view.rows, item)) {
          row.partial = true;
          continue;
        }
        const id = await openTile(page, projectId, item.name, "image");
        row.media_ids.push(id);
        if (!images.some(image => image.id === id)) images.push({ id, name: item.name, collection_id: row.id });
        view = await collectionView(page, projectId, row.id);
      }
      partial.collection ||= row.partial;
    }
  });
  let styleMemories = [];
  if (params.include_style === false) {
    partial.style_memory = true;
  } else {
    await measure(timings, "style_memories", async () => {
      await ready(page, projectId);
      await startRpcCapture(page);
      try {
        await openAgentSettings(page);
        const cards = await readMemories(page);
        if (!cards || cards.some(card => !card.id)) partial.style_memory = true;
        styleMemories = (cards ?? []).filter(card => card.id).map(({ id, name, description, enabled }) =>
          ({ id, name, description, enabled, media_ids: [] }));
      } finally {
        await stopRpcCapture(page);
        await leaveAgentMode(page);
      }
    });
  }
  return { project_id: projectId, images, characters, collections, style_memories: styleMemories, partial };
}
