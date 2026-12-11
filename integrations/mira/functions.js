export async function summary(args, ctx) {
  const folder = 'apps/messagehub-data';
  const files = await ctx.space.files.list(folder);
  const snapshot = files.find(file => file.name === 'summary.json' && !file.dir);
  if (!snapshot) return null;

  const file = await ctx.space.files.read(snapshot.path);
  const data = JSON.parse(file.text);
  const { version, sample, updatedAt, todo, review, completed } = data;
  const validCount = value => Number.isSafeInteger(value) && value >= 0;
  if (version !== 1 || typeof sample !== 'boolean' || typeof updatedAt !== 'string' || !Number.isFinite(Date.parse(updatedAt)) ||
      ![todo, review, completed].every(validCount)) {
    throw new Error('待办快照格式无效');
  }
  return { sample, updatedAt, todo, review, completed };
}
