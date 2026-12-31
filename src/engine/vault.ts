export interface VaultStatus {
  /** Vaults, die Obsidian auf diesem Rechner kennt. */
  vaults: string[];
  path: string | null;
  folder: string | null;
  error: string | null;
  /** Dateien, die der letzte Abgleich nicht übernehmen konnte. */
  problems: string[];
  notes?: number;
  /** Sekunden seit 1970; fehlt vor dem ersten Abgleich. */
  synced_at?: number;
}

export function describeVault(status: VaultStatus): { text: string; isError: boolean } {
  if (status.error) return { text: status.error, isError: true };
  if (!status.path) {
    return status.vaults.length > 0
      ? { text: 'Noch kein Vault verbunden.', isError: false }
      : { text: 'Kein Vault gefunden. Lege in Obsidian einen an und öffne ihn einmal.', isError: false };
  }
  if (status.synced_at === undefined) return { text: 'Verbunden, der erste Abgleich läuft gleich.', isError: false };
  const when = new Date(status.synced_at * 1000).toLocaleTimeString('de-DE', { timeStyle: 'short' });
  const notes = `${status.notes ?? 0} ${status.notes === 1 ? 'Notiz' : 'Notizen'}`;
  return { text: `${notes} in ${status.folder ?? status.path}, zuletzt abgeglichen um ${when} Uhr.`, isError: false };
}
