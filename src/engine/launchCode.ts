import { postBackendJson } from './apiClient.ts';

const LAUNCH_CODE = /^#code=([A-Za-z0-9_-]+)$/;

/** Nimmt den Einmalcode aus dem Startlink (`/#code=...`) und entfernt ihn aus der Adresszeile. */
export function takeLaunchCode(
  location: Pick<Location, 'hash' | 'pathname' | 'search'>,
  history: Pick<History, 'replaceState'>
): string | null {
  const code = LAUNCH_CODE.exec(location.hash)?.[1];
  if (!code) return null;
  history.replaceState(null, '', `${location.pathname}${location.search}`);
  return code;
}

/** Tauscht den Einmalcode gegen das API-Token des Servers, von dem die Seite stammt. */
export async function redeemLaunchCode(origin: string, code: string): Promise<string> {
  return (await postBackendJson<{ token: string }>(origin, '/api/launch', { code })).token;
}
