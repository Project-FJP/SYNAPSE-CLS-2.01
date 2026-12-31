const STORAGE_KEY = 'synapse_api_token';
const LAUNCH_HASH = /^#token=([A-Za-z0-9._~-]+)$/;

export interface LaunchToken {
  token: string;
  apiBase: string;
}

/**
 * Übernimmt das Token aus dem Startlink des API-Servers (`/#token=...`) und entfernt es aus der
 * Adresszeile. sessionStorage hält es nur für diesen Tab, damit ein Neuladen nicht abmeldet.
 */
export function takeLaunchToken(
  location: Pick<Location, 'hash' | 'origin' | 'pathname' | 'search'>,
  history: Pick<History, 'replaceState'>,
  storage: Pick<Storage, 'getItem' | 'setItem'>
): LaunchToken | null {
  const fromLink = LAUNCH_HASH.exec(location.hash)?.[1];
  if (fromLink) {
    history.replaceState(null, '', `${location.pathname}${location.search}`);
    storage.setItem(STORAGE_KEY, fromLink);
  }
  const token = fromLink ?? storage.getItem(STORAGE_KEY);
  return token ? { token, apiBase: location.origin } : null;
}
