async function operation({ page }) {
  const url = new URL(await page.url());
  return { origin: url.origin, project_id: url.pathname.match(PROJECT)?.[1] ?? null };
}
