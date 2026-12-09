const NAME = "form input.name-input";
const FROM_PROJECT = /(?:^|\n)(从项目中添加|Add from project)$/i;

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, change } = params;
  const [portrait] = change.media_ids;
  const portraitName = await mediaTitle(page, projectId, portrait);
  let id = change.entity_id;
  await measure(timings, "project_ready", async () => {
    if (!id) {
      await allMedia(page, projectId);
      const names = (await listGrid(page)).rows.filter(row => row.kind === "character" && row.name === change.name);
      if (names.length) {
        throw new FlowError("character_conflict", "An unbound Flow character already has this name.");
      }
    } else {
      await ready(page, projectId, `/character/${id}`, PERSONALITY);
    }
  });
  await measure(timings, "attach", async () => {
    if (!id) {
      await click(page, ADD_MEDIA, "Open project media actions");
      await choose(page, '[role="menuitem"]', /(?:^|\n)(创建角色|Create character)$/i, "Open new character editor");
      await page.waitForURL(`**/project/${projectId}/character`, { timeout: 8000 });
      await choose(page, "button", FROM_PROJECT, "Choose portrait from project");
      await mediaPickerChoose(page, portraitName, false);
      await page.waitForURL(`**/project/${projectId}/character/*`, { timeout: 20000 });
      id = await entityId(page, projectId, "character");
    }
    fields.entity_id = id;
    await wait(page, PERSONALITY);
    if (change.previous_media_ids?.length && change.previous_media_ids[0] !== portrait) {
      throw new FlowError("portrait_replacement", "Replace the bound character's portrait in Flow before syncing it.");
    }
    const current = await page.evaluate(({ name, description }) => ({
      name: document.querySelector(name)?.value,
      description: document.querySelector(description)?.value,
    }), { name: NAME, description: PERSONALITY });
    if (current.name !== change.name) {
      await click(page, 'form button[aria-label="修改名称"], form button[aria-label="Edit name"]', "Edit character name");
      await replaceText(page, NAME, change.name, "Enter");
    }
    if (current.description !== (change.description ?? "")) {
      await replaceText(page, PERSONALITY, change.description ?? "", "Tab");
    }
    if (change.voice) await setVoice(page, change.voice);
  });
  await choose(page, "button", /^(完成|Done)$/i, "Save Flow character changes");
  await page.waitForURL(projectUrl(projectId), { timeout: 15000 });
  await ready(page, projectId, `/character/${id}`, PERSONALITY);
  const record = await page.evaluate(({ name, description }) => {
    const field = document.querySelector(description);
    const voice = [...field.closest("form").querySelectorAll("button")]
      .find(button => button.innerText.includes("voice_selection"))?.innerText.split("\n").at(-1);
    return { name: document.querySelector(name)?.value, description: field.value, voice: voice && !/选择语音|Select voice/i.test(voice) ? voice : null };
  }, { name: NAME, description: PERSONALITY });
  if (record.name !== change.name || record.description !== (change.description ?? "") ||
      (change.voice && record.voice?.toLowerCase() !== change.voice.toLowerCase())) {
    throw new FlowError("character_readback", "Flow did not retain the requested character fields.");
  }
  return { entity_id: id, entity: { id, ...record }, media_ids: change.media_ids };
}

async function setVoice(page, voice) {
  const formButtons = "form button";
  const control = await select(page, formButtons, /voice_selection|添加语音|Add voice/i);
  const current = await page.evaluate(() => [...document.querySelectorAll("form button")]
    .find(button => button.innerText.includes("voice_selection"))?.innerText.split("\n").at(-1));
  if (current?.toLowerCase() === voice.toLowerCase()) return;
  await click(page, control, "Open character voice presets");
  await choose(page, ".cdk-overlay-pane button, .cdk-overlay-pane [role=option]", exact(voice), "Choose preset character voice");
  await choose(page, ".cdk-overlay-pane button", /^(添加到角色|Add to character)$/i, "Save preset character voice");
}
