import axios from 'axios';
import * as React from 'react';
import { Button } from 'react-bootstrap';
import { ClipboardCheck, Folder } from 'react-bootstrap-icons';

export type FolderKind = 'static' | 'dynamic';

interface FolderConfig {
  available: boolean;
  helper_url?: string;
}

interface FolderInfo {
  available: boolean;
  folder?: string;
  relative_path?: string;
  error?: string;
}

export interface FolderTarget {
  kind: FolderKind;
  id: string;
  helperUrl: string;
  relativePath: string;
}

interface JsonResponse {
  status: number;
  data: any;
}

export type GetJson = (url: string) => Promise<JsonResponse>;
export type FetchLike = (url: string, options?: RequestInit) => Promise<{
  ok: boolean;
  status: number;
  json(): Promise<any>;
}>;

export type FolderLaunchResult = { ok: true } | { ok: false; error: string; status?: number };
export type FolderPathResult = { ok: true; path: string } | { ok: false; error: string; status?: number };

const helperSessions: Record<string, string> = {};

export function rememberFolderSession(helperUrl: string, token: string): void {
  helperSessions[helperUrl.replace(/\/+$/, '')] = token;
}

export function forgetFolderSession(helperUrl: string): void {
  delete helperSessions[helperUrl.replace(/\/+$/, '')];
}

export function folderSessionToken(helperUrl: string): string | undefined {
  return helperSessions[helperUrl.replace(/\/+$/, '')];
}

const defaultGet: GetJson = async url => {
  try {
    const response = await axios.get(url);
    return { status: response.status, data: response.data };
  } catch (error) {
    const response = error && (error as any).response;
    return { status: response ? response.status : 0, data: response ? response.data : undefined };
  }
};

const defaultFetch: FetchLike = (url, options) => fetch(url, options);

export function normalizeFolderConfig(data: any): FolderConfig | null {
  if (!data || typeof data !== 'object' || data.available !== true) {
    return null;
  }
  if (typeof data.helper_url !== 'string' || !data.helper_url.trim()) {
    return null;
  }
  return { available: true, helper_url: data.helper_url };
}

export function normalizeFolderInfo(data: any): FolderInfo | null {
  if (!data || typeof data !== 'object' || data.available !== true) {
    return null;
  }
  if (
    typeof data.folder !== 'string' ||
    typeof data.relative_path !== 'string' ||
    data.relative_path.startsWith('/') ||
    data.relative_path.split('/').some((part: string) => !part || part === '.' || part === '..')
  ) {
    return null;
  }
  return {
    available: true,
    folder: data.folder,
    relative_path: data.relative_path,
    error: typeof data.error === 'string' ? data.error : undefined,
  };
}

/**
 * Resolve the configured local mapping for a completed result. Returns null
 * when the deployment is remote, the result is ineligible, or configuration is
 * incomplete, which keeps the folder action hidden.
 */
export async function loadFolderTarget(
  kind: FolderKind,
  id: string,
  get: GetJson = defaultGet
): Promise<FolderTarget | null> {
  try {
    const configResponse = await get('/api/local-folder/');
    const config = normalizeFolderConfig(configResponse.data);
    if (!config || !config.helper_url) {
      return null;
    }
    const infoResponse = await get(`/api/local-folder/${kind}/${encodeURIComponent(id)}/`);
    const info = normalizeFolderInfo(infoResponse.data);
    if (!info || !info.relative_path || info.folder !== id) {
      return null;
    }
    return {
      kind,
      id,
      helperUrl: config.helper_url,
      relativePath: info.relative_path,
    };
  } catch (error) {
    return null;
  }
}

async function helperPost(
  helperUrl: string,
  endpoint: string,
  options: RequestInit,
  fetcher: FetchLike
): Promise<{ ok: boolean; status: number; data: any }> {
  const base = helperUrl.replace(/\/+$/, '');
  let response;
  try {
    response = await fetcher(`${base}/${endpoint}`, options);
  } catch {
    return { ok: false, status: 0, data: undefined };
  }
  let data: any;
  try {
    data = await response.json();
  } catch {
    data = undefined;
  }
  return { ok: response.ok, status: response.status, data };
}

export async function pairFolderHelper(
  helperUrl: string,
  code: string,
  fetcher: FetchLike = defaultFetch
): Promise<{ ok: true; token: string } | { ok: false; error: string; status?: number }> {
  const response = await helperPost(helperUrl, 'pair', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  }, fetcher);
  if (!response.ok) {
    const message = response.data && typeof response.data.error === 'string'
      ? response.data.error
      : 'Could not pair with the local folder helper.';
    return { ok: false, error: message, status: response.status };
  }
  if (!response.data || response.data.paired !== true || typeof response.data.token !== 'string') {
    return { ok: false, error: 'Local folder helper returned an invalid pairing response.' };
  }
  return { ok: true, token: response.data.token };
}

export async function launchFolder(
  helperUrl: string,
  token: string,
  kind: FolderKind,
  id: string,
  fetcher: FetchLike = defaultFetch
): Promise<FolderLaunchResult> {
  const response = await helperPost(helperUrl, 'open', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ kind, id }),
  }, fetcher);
  if (!response.status) {
    return { ok: false, error: 'Local folder helper is not reachable.' };
  }
  if (!response.ok) {
    const message = response.data && typeof response.data.error === 'string'
      ? response.data.error
      : `Could not open folder (${response.status}).`;
    return { ok: false, error: message, status: response.status };
  }
  if (!response.data || response.data.opened !== true) {
    return { ok: false, error: 'Local folder helper returned an invalid response.' };
  }
  return { ok: true };
}

export async function resolveFolderPath(
  helperUrl: string,
  token: string,
  kind: FolderKind,
  id: string,
  fetcher: FetchLike = defaultFetch
): Promise<FolderPathResult> {
  const response = await helperPost(helperUrl, 'path', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ kind, id }),
  }, fetcher);
  if (!response.status) {
    return { ok: false, error: 'Local folder helper is not reachable.' };
  }
  if (!response.ok) {
    const message = response.data && typeof response.data.error === 'string'
      ? response.data.error
      : `Could not resolve folder path (${response.status}).`;
    return { ok: false, error: message, status: response.status };
  }
  if (!response.data || response.data.available !== true ||
      typeof response.data.path !== 'string' || !response.data.path.startsWith('/')) {
    return { ok: false, error: 'Local folder helper returned an invalid path response.' };
  }
  return { ok: true, path: response.data.path };
}

export async function copyFolderPath(path: string): Promise<void> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
    await navigator.clipboard.writeText(path);
    return;
  }
  if (typeof document === 'undefined') {
    throw new Error('Clipboard is unavailable.');
  }
  const field = document.createElement('textarea');
  field.value = path;
  field.setAttribute('readonly', '');
  field.style.position = 'fixed';
  field.style.opacity = '0';
  document.body.appendChild(field);
  field.select();
  let copied = false;
  try {
    copied = document.execCommand('copy');
  } finally {
    document.body.removeChild(field);
  }
  if (!copied) {
    throw new Error('Clipboard is unavailable.');
  }
}

interface ViewProps {
  show: boolean;
  launching: boolean;
  launchError?: string;
  canCopy: boolean;
  copied: boolean;
  className?: string;
  onOpen: () => void;
  onCopy: () => void;
}

/**
 * Presentational compact folder action. Copy Folder Path appears only after a
 * launch attempt fails while a validated local mapping is available.
 */
export const FolderActionView: React.FC<ViewProps> = props => {
  const { show, launching, launchError, canCopy, copied, className, onOpen, onCopy } = props;
  if (!show) {
    return null;
  }
  return (
    <span className={`folder-action d-inline-flex align-items-center${className ? ' ' + className : ''}`}>
      <Button
        type="button"
        size="sm"
        variant="outline-secondary"
        disabled={launching}
        title="Open result folder"
        aria-label="Open result folder"
        onClick={onOpen}>
        <Folder />
      </Button>
      {launchError && canCopy && (
        <>
          <Button
            type="button"
            size="sm"
            variant="outline-secondary"
            className="ml-1"
            title={`${launchError} Copy the folder path instead.`}
            aria-label="Copy folder path"
            onClick={onCopy}>
            {copied ? (
              <>
                <ClipboardCheck className="mr-1" />
                Copied
              </>
            ) : (
              'Copy Folder Path'
            )}
          </Button>
          <span className="sr-only" role="alert">
            {launchError}
          </span>
        </>
      )}
    </span>
  );
};

interface Props {
  kind: FolderKind;
  id: string;
  className?: string;
  loadTarget?: (kind: FolderKind, id: string) => Promise<FolderTarget | null>;
  launch?: (target: FolderTarget) => Promise<FolderLaunchResult>;
}

interface State {
  target?: FolderTarget;
  copyPath?: string;
  token?: string;
  launching: boolean;
  launchError?: string;
  canCopy: boolean;
  copied: boolean;
}

class FolderAction extends React.Component<Props, State> {
  private mounted = false;

  constructor(props: Props) {
    super(props);
    this.state = {
      target: undefined,
      copyPath: undefined,
      token: undefined,
      launching: false,
      launchError: undefined,
      canCopy: false,
      copied: false,
    };
  }

  componentDidMount(): void {
    this.mounted = true;
    void this.load();
  }

  componentDidUpdate(prevProps: Props): void {
    if (prevProps.kind !== this.props.kind || prevProps.id !== this.props.id) {
      this.setState({
        target: undefined, copyPath: undefined, launching: false,
        launchError: undefined, canCopy: false, copied: false,
      });
      void this.load();
    }
  }

  componentWillUnmount(): void {
    this.mounted = false;
  }

  load = async (): Promise<void> => {
    const { kind, id } = this.props;
    const loader = this.props.loadTarget || loadFolderTarget;
    let target: FolderTarget | null = null;
    try {
      target = await loader(kind, id);
    } catch (error) {
      target = null;
    }
    if (!this.mounted || this.props.kind !== kind || this.props.id !== id) {
      return;
    }
    this.setState({
      target: target || undefined,
      token: target ? folderSessionToken(target.helperUrl) : undefined,
    });
  };

  open = (): void => {
    void this.tryOpen();
  };

  tryOpen = async (): Promise<void> => {
    const target = this.state.target;
    if (!target || this.state.launching) {
      return;
    }
    this.setState({ launching: true, launchError: undefined, canCopy: false, copied: false, copyPath: undefined });
    let result: FolderLaunchResult;
    try {
      let token = this.state.token || folderSessionToken(target.helperUrl);
      if (!token) {
        const code = typeof window !== 'undefined'
          ? window.prompt('Enter the one-time pairing code printed by the local folder helper.')
          : null;
        if (!code) {
          throw new Error('Pairing code is required to open local result folders.');
        }
        const paired = await pairFolderHelper(target.helperUrl, code);
        if (!paired.ok) {
          throw new Error(paired.error);
        }
        token = paired.token;
        rememberFolderSession(target.helperUrl, token);
        if (this.mounted) {
          this.setState({ token });
        }
      }
      result = this.props.launch
        ? await this.props.launch(target)
        : await launchFolder(target.helperUrl, token, target.kind, target.id);
    } catch (error) {
      result = { ok: false, error: String(error) };
    }
    if (!this.mounted) {
      return;
    }
    if (result.ok) {
      this.setState({ launching: false, launchError: undefined, canCopy: false });
    } else {
      const token = result.status === 401 ? undefined : (this.state.token || folderSessionToken(target.helperUrl));
      if (result.status === 401) {
        forgetFolderSession(target.helperUrl);
      }
      let path: string | undefined;
      if (token) {
        const resolved = await resolveFolderPath(target.helperUrl, token, target.kind, target.id);
        if (resolved.ok) {
          path = resolved.path;
        }
      }
      if (!this.mounted) {
        return;
      }
      this.setState({
        copyPath: path,
        token,
        launching: false,
        launchError: result.error,
        canCopy: Boolean(path),
      });
    }
  };

  copy = (): void => {
    void this.tryCopy();
  };

  tryCopy = async (): Promise<void> => {
    const path = this.state.copyPath;
    if (!path) {
      return;
    }
    try {
      await copyFolderPath(path);
      if (this.mounted) {
        this.setState({ copied: true });
      }
    } catch (error) {
      if (this.mounted) {
        this.setState({ copied: false, launchError: 'Could not copy the folder path.' });
      }
    }
  };

  render(): JSX.Element | null {
    const { target, launching, launchError, canCopy, copied } = this.state;
    return (
      <FolderActionView
        show={Boolean(target)}
        launching={launching}
        launchError={launchError}
        canCopy={canCopy}
        copied={copied}
        className={this.props.className}
        onOpen={this.open}
        onCopy={this.copy}
      />
    );
  }
}

export default FolderAction;
