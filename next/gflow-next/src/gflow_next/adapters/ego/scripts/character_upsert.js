const NAME = "form input.name-input";
const FROM_PROJECT = /(?:^|\n)(从项目中添加|Add from project)$/i;

async function operation({ params, page, timings, fields }) {
  const { project_id: projectId, change } = params;
  const [portrait] = change.media_ids;
  const portraitName = await mediaTitle(page, projectId, portrait);
  await startRpcCapture(page);
  try {
    return await upsert(page, projectId, change, portrait, portraitName, change.entity_id, timings, fields);
  } finally {
    await stopRpcCapture(page);
  }
}

async function upsert(page, projectId, change, portrait, portraitName, id, timings, fields) {
  await measure(timings, "project_ready", async () => {
    if (!id) {
      await allMedia(page, projectId);
      const names = (await scanGrid(page)).rows.filter(row => row.kind === "character" && row.name === change.name);
      if (names.length) {
        throw new FlowError("character_conflict", "An unbound Flow character already has this name.");
      }
    } else {
      await ready(page, projectId, `/character/${id}`, PERSONALITY);
    }
  });
  let created = false;
  await measure(timings, "attach", async () => {
    if (!id) {
      await click(page, ADD_MEDIA, "Open project media actions");
      await choose(page, '[role="menuitem"]', /(?:^|\n)(创建角色|Create character)$/i, "Open new character editor");
      await page.waitForURL(`**/project/${projectId}/character`, { timeout: 8000 });
      await choose(page, "button", FROM_PROJECT, "Choose portrait from project");
      await mediaPickerChoose(page, portraitName, false);
      await page.waitForURL(`**/project/${projectId}/character/*`, { timeout: 20000 });
      id = await entityId(page, projectId, "character");
      created = true;
    }
    fields.entity_id = id;
    if (change.previous_media_ids?.length && change.previous_media_ids[0] !== portrait) {
      throw new FlowError("portrait_replacement", "Replace the bound character's portrait in Flow before syncing it.");
    }
    let current = { name: "", description: "" };
    if (created) {
      await wait(page, PERSONALITY);
      await page.waitForTimeout(800);
    } else {
      current = await characterRecord(page);
    }
    await rpcPayloads(page, "rzMKMb");
    if (current.name !== change.name) {
      await click(page, 'form button[aria-label="修改名称"], form button[aria-label="Edit name"]', "Edit character name");
      await replaceText(page, NAME, change.name, "Enter");
      await awaitRpc(page, "rzMKMb");
    }
    if (current.description !== (change.description ?? "")) {
      await replaceText(page, PERSONALITY, change.description ?? "", "Tab");
      await awaitRpc(page, "rzMKMb");
    }
    if (change.voice && await setVoice(page, change.voice)) await awaitRpc(page, "rzMKMb");
  });
  await choose(page, "button", /^(完成|Done)$/i, "Save Flow character changes");
  await page.waitForURL(projectUrl(projectId), { timeout: 15000 });
  const matches = record => record.name === change.name && record.description === (change.description ?? "") &&
    (!change.voice || record.voice?.toLowerCase() === change.voice.toLowerCase());
  const record = await measure(timings, "readback", async () => {
    await ready(page, projectId, `/character/${id}`, PERSONALITY);
    let seen = await characterRecord(page);
    // The app may show its cached copy of a just-created character; reload to read the stored one.
    for (let round = 0; round < 4 && !matches(seen); round++) {
      await page.waitForTimeout(1000);
      await page.reload();
      seen = await characterRecord(page);
    }
    return seen;
  });
  if (!matches(record)) throw new FlowError("character_readback", "Flow did not retain the requested character fields.");
  return { entity_id: id, entity: { id, ...record }, media_ids: change.media_ids };
}

async function setVoice(page, voice) {
  const formButtons = "form button";
  const control = await select(page, formButtons, /voice_selection|添加语音|Add voice/i);
  const current = await page.evaluate(() => [...document.querySelectorAll("form button")]
    .find(button => button.innerText.includes("voice_selection"))?.innerText.split("\n").at(-1));
  if (current?.toLowerCase() === voice.toLowerCase()) return false;
  await click(page, control, "Open character voice presets");
  await choose(page, ".cdk-overlay-pane button, .cdk-overlay-pane [role=option]", exact(voice), "Choose preset character voice");
  await choose(page, ".cdk-overlay-pane button", /^(添加到角色|Add to character)$/i, "Save preset character voice");
  return true;
}
