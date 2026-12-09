async function operation({ params, page, timings }) {
  const projectId = params.project_id;
  await measure(timings, "project_ready", () => ready(page, projectId));
  const grid = await listGrid(page);
  const images = [];
  const characters = [];
  const collections = await page.evaluate(() => [...document.querySelectorAll("mat-nav-list li [data-item-id]")]
    .map(row => ({ id: row.dataset.itemId, name: row.querySelector(".item-label")?.textContent.trim() }))
    .filter(row => row.name));
  const partial = { image: grid.partial, character: grid.partial, collection: false, style_memory: true };
  for (const row of grid.rows) {
    if (grid.rows.filter(other => other.kind === row.kind && other.name === row.name).length !== 1) {
      partial[row.kind] = true;
      continue;
    }
    const id = await openTile(page, projectId, row.name, row.kind);
    if (row.kind === "image") {
      images.push({ id, name: row.name });
    } else {
      await wait(page, PERSONALITY);
      const details = await page.evaluate(selector => {
        const field = document.querySelector(selector);
        const voice = [...field.closest("form").querySelectorAll("button")]
          .find(button => button.innerText.includes("voice_selection"))?.innerText.split("\n").at(-1);
        return { description: field.value, voice: voice && !/选择语音|Select voice/i.test(voice) ? voice : null };
      }, PERSONALITY);
      characters.push({ id, name: row.name, ...details });
    }
    await ready(page, projectId);
  }
  for (const row of collections) {
    const result = await collectionView(page, projectId, row.id);
    row.media_ids = result.rows.flatMap(({ name, kind }) => {
      const matches = images.filter(image => image.name === name);
      return kind === "image" && matches.length === 1 ? [matches[0].id] : [];
    });
    row.partial = result.partial || row.media_ids.length !== result.rows.length;
    await allMedia(page, projectId);
  }
  return { project_id: projectId, images, characters, collections, style_memories: [], partial };
}
