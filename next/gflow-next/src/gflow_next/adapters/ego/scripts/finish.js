async function operation({ task }) {
  await task.finish({ keep: [] });
  return { closed: true };
}
