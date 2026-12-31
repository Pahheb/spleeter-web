interface Session {
  port: number;
  token: string;
}

export type FolderKind = 'static' | 'dynamic';
export type FolderAction = 'open' | 'copy';

interface FolderResult {
  path: string;
  opened: boolean | null;
}

const storageKey = 'spleeter-local-folders';
const pairing = /^([1-9][0-9]{0,4})\.([A-Za-z0-9_-]{43})$/;
export const folderSessionChanged = 'spleeter-folder-session-changed';
let session: Session | undefined;

function parse(value: string): Session | undefined {
  const match = pairing.exec(value);
  return match && Number(match[1]) <= 65535 ? { port: Number(match[1]), token: match[2] } : undefined;
}

function readPairing(): void {
  if (!window.location.hash.startsWith('#local-folders=')) {
    return;
  }
  const value = window.location.hash.slice('#local-folders='.length);
  window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
  const next = parse(value);
  if (!next) {
    return;
  }
  session = next;
  try {
    window.sessionStorage.setItem(storageKey, value);
  } catch {
    // The active tab can still use the bridge when storage is disabled.
  }
  window.dispatchEvent(new Event(folderSessionChanged));
}

export function initializeFolderSession(): void {
  if (window.location.protocol !== 'http:' || window.location.hostname !== '127.0.0.1') {
    // Never use or retain a bridge token when a pairing URL is opened on another host.
    if (window.location.hash.startsWith('#local-folders=')) {
      window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
    }
    return;
  }
  try {
    session = parse(window.sessionStorage.getItem(storageKey) || '');
  } catch {
    // Session storage is optional.
  }
  readPairing();
  window.addEventListener('hashchange', readPairing);
}

export const hasFolderSession = (): boolean => !!session;

export async function folderRequest(
  kind: FolderKind,
  id: string,
  action: FolderAction
): Promise<FolderResult | undefined> {
  const active = session;
  if (!active) {
    return undefined;
  }
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 9000);
  try {
    const response = await fetch('http://127.0.0.1:' + active.port + '/result', {
      method: 'POST',
      credentials: 'omit',
      cache: 'no-store',
      signal: controller.signal,
      headers: { Authorization: 'Bearer ' + active.token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, id, action }),
    });
    const data = await response.json();
    if (session !== active) {
      return undefined;
    }
    if (!response.ok) {
      throw new Error(data.error || 'The folder helper could not locate this result.');
    }
    return data;
  } catch (error) {
    if (session !== active) {
      return undefined;
    }
    throw new Error(error instanceof Error && error.name === 'Error' ? error.message : 'Local folder helper unavailable.');
  } finally {
    window.clearTimeout(timeout);
  }
}
