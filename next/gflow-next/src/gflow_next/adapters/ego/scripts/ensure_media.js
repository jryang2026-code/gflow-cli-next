async function operation({ params, page, timings }) {
  const { project_id: projectId, name, file } = params;
  await measure(timings, "project_ready", () => ready(page, projectId));
  return measure(timings, "upload", async () => {
    const target = tileSelector(name, "flow-image-tile img");
    const existing = await page.evaluate(selector => document.querySelectorAll(selector).length, target);
    if (existing > 1) throw new FlowError("ambiguous_media", "Multiple items match this content address.");
    if (existing === 0) {
      await click(page, ADD_MEDIA, "Open project upload menu");
      const upload = await select(page, '[role="menuitem"]', /(?:^|\n)(上传|Upload)$/i);
      await fileChooser(page, upload, "Upload content-addressed reference", file);
      await waitForTile(page, name, "flow-image-tile img");
    }
    const mediaId = await openTile(page, projectId, name, "image");
    await ready(page, projectId);
    return { media_id: mediaId, name, cache_hit: existing === 1 };
  });
}
