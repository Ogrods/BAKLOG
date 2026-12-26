/** Save pending personal changes before starting a fetch. */
export async function flushPersonalBeforeFetch(logEvent) {
  const { personalStore } = await import('../../personal-store.js');
  if (await personalStore.flushBeforeFetch()) return true;
  logEvent('error', '[client] Could not save your library changes. The refresh was not started; try again.');
  return false;
}
