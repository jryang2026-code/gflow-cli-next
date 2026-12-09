async function operation({ params, page, timings }) {
  const { project_id: projectId, name, file } = params;
  await measure(timings, "project_ready", () => ready(page, projectId));
  // The content-addressed name is searched project-wide because filed media leave the root grid.
  const existing = await measure(timings, "lookup", () => searchMedia(page, projectId, name));
  if (existing > 1) throw new FlowError("ambiguous_media", "Multiple items match this content address.");
  if (existing === 0) {
    await measure(timings, "upload", async () => {
      await page.goto(projectUrl(projectId));
      await ready(page, projectId);
      const tile = tileSelector(name, "flow-image-tile img");
      const before = await page.evaluate(selector => document.querySelectorAll(selector).length, tile);
      if (before) throw new FlowError("ambiguous_media", "Search and the project grid disagree about this upload.");
      await click(page, ADD_MEDIA, "Open project upload menu");
      const upload = await select(page, '[role="menuitem"]', /(?:^|\n)(上传|Upload)$/i);
      await fileChooser(page, upload, "Upload content-addressed reference", file);
      await waitForTile(page, name, "flow-image-tile img");
    });
  }
  const mediaId = await measure(timings, "verify", () => openTile(page, projectId, name, "image"));
  await ready(page, projectId);
  return { media_id: mediaId, name, cache_hit: existing === 1 };
}
