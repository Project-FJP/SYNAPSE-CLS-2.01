import fs from 'node:fs/promises';
import path from 'node:path';

export function isDeniedWorkspacePath(relPath: string): boolean {
  const normalized = (relPath || '').replace(/\0/g, '').replace(/\\/g, '/').trim();
  if (!normalized || normalized === '.') return false;
  const segments = normalized.split('/').filter(Boolean);
  for (const seg of segments) {
    const lower = seg.toLowerCase();
    if (lower === '.git' || lower === 'node_modules') return true;
    if (lower === '.env' || lower.startsWith('.env.')) return true;
    if (lower.endsWith('.pem') || lower.endsWith('.key')) return true;
    if (
      lower === 'id_rsa' ||
      lower.startsWith('id_rsa.') ||
      lower === 'id_ed25519' ||
      lower.startsWith('id_ed25519.')
    ) {
      return true;
    }
  }
  return false;
}

function isWithinBase(baseDir: string, candidate: string): boolean {
  if (candidate === baseDir) return true;
  const rel = path.relative(baseDir, candidate);
  return rel !== '' && !rel.startsWith('..') && !path.isAbsolute(rel);
}

async function resolveExistingAncestorReal(targetPath: string): Promise<string> {
  let probe = path.resolve(targetPath);
  const missingTail: string[] = [];
  while (true) {
    try {
      const realProbe = await fs.realpath(probe);
      return missingTail.length > 0 ? path.join(realProbe, ...missingTail.reverse()) : realProbe;
    } catch {
      const parent = path.dirname(probe);
      if (parent === probe) {
        return path.resolve(targetPath);
      }
      missingTail.push(path.basename(probe));
      probe = parent;
    }
  }
}

export async function resolveConfinedPath(
  baseDir: string,
  unsafeRelativePath: string,
  _options: { forWrite?: boolean } = {}
): Promise<string> {
  const raw = unsafeRelativePath || '';
  if (raw.includes('\0')) {
    throw new Error('Zugriff außerhalb des erlaubten Arbeitsverzeichnisses verweigert (Pfad-Schutz).');
  }
  const normalizedInput = raw.trim();
  const baseLexical = path.resolve(baseDir);
  const baseReal = await resolveExistingAncestorReal(baseLexical);

  if (!normalizedInput || normalizedInput === '.' || normalizedInput === '/') {
    return baseReal;
  }

  const candidateLexical = path.resolve(baseLexical, normalizedInput);
  if (!isWithinBase(baseLexical, candidateLexical)) {
    throw new Error('Zugriff außerhalb des erlaubten Arbeitsverzeichnisses verweigert (Pfad-Schutz).');
  }

  const candidateReal = await resolveExistingAncestorReal(candidateLexical);
  if (!isWithinBase(baseReal, candidateReal)) {
    throw new Error('Zugriff außerhalb des erlaubten Arbeitsverzeichnisses verweigert (Symlink-Schutz).');
  }
  return candidateReal;
}
