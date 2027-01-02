/**
 * Verborgenes Fenster: Daueranimationen halten an (CSS über :root[data-app-hidden]).
 * Der Browser meldet verdeckte Tabs über visibilitychange; WebView2 meldet ein minimiertes Fenster
 * nicht zuverlässig, darum schickt die Desktop-App zusätzlich „synapse:window-hidden“.
 */
export const WINDOW_HIDDEN_EVENT = 'synapse:window-hidden';

export function isAppHidden(documentHidden: boolean, nativeHidden: boolean): boolean {
  return documentHidden || nativeHidden;
}

export function installWindowVisibility(): () => void {
  if (typeof document === 'undefined' || typeof window === 'undefined') return () => undefined;
  const root = document.documentElement;
  let nativeHidden = false;
  const apply = () => {
    if (isAppHidden(document.visibilityState === 'hidden', nativeHidden)) root.dataset.appHidden = '';
    else delete root.dataset.appHidden;
  };
  const onNative = (e: Event) => {
    nativeHidden = Boolean((e as CustomEvent<unknown>).detail);
    apply();
  };
  apply();
  document.addEventListener('visibilitychange', apply);
  window.addEventListener(WINDOW_HIDDEN_EVENT, onNative);
  return () => {
    document.removeEventListener('visibilitychange', apply);
    window.removeEventListener(WINDOW_HIDDEN_EVENT, onNative);
  };
}
