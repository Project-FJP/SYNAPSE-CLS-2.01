export type BackupKind = 'daily' | 'manual' | 'update' | 'restore';

export interface BackupEntry {
  name: string;
  kind: BackupKind;
  /** Sekunden seit 1970. */
  created_at: number;
  size_bytes: number;
  notes: number | null;
}

export interface BackupStatus {
  folder: string;
  error: string | null;
  backups: BackupEntry[];
}

const KINDS: Record<BackupKind, string> = {
  daily: 'täglich',
  manual: 'von Hand',
  update: 'vor einem Update',
  restore: 'vor dem Wiederherstellen',
};

export function describeBackup(entry: BackupEntry): string {
  const when = new Date(entry.created_at * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
  const notes = entry.notes === null ? 'nicht lesbar' : `${entry.notes} ${entry.notes === 1 ? 'Notiz' : 'Notizen'}`;
  const size = (entry.size_bytes / 1_000_000).toLocaleString('de-DE', { maximumFractionDigits: 1 });
  return `${when}, ${KINDS[entry.kind]}, ${notes}, ${size} MB`;
}

export function describeBackups(status: BackupStatus): { text: string; isError: boolean } {
  if (status.error) return { text: status.error, isError: true };
  if (status.backups.length === 0) return { text: 'Noch keine Sicherung vorhanden.', isError: false };
  return { text: `${status.backups.length} Sicherungen in ${status.folder}`, isError: false };
}
