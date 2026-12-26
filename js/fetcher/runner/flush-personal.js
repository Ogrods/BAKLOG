/** Save pending personal changes before starting a fetch. */
export async function flushPersonalBeforeFetch(logEvent) {
  const { personalStore } = await import('../../personal-store.js');
  if (await personalStore.flushBeforeFetch()) return true;
  if (personalStore.hasPendingMigration?.()) {
    logEvent('error', '[client] Upload or dismiss the browser-only library data before starting a refresh.');
  } else if (personalStore.isProfileSwitchSaveBlocked?.()) {
    logEvent('error', '[client] A profile switch is in progress. The refresh was not started.');
  } else {
    logEvent('error', '[client] Could not save your library changes. The refresh was not started; try again.');
  }
  return false;
}
