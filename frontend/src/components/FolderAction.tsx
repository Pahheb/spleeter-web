import axios from 'axios';
import * as React from 'react';
import { Button } from 'react-bootstrap';
import { ClipboardCheck, Folder } from 'react-bootstrap-icons';

export type FolderKind = 'static' | 'dynamic';

interface FolderConfig {
  available: boolean;
  helper_url?: string;
  token?: string;
}

interface FolderInfo {
  available: boolean;
  folder?: string;
  relative_path?: string;
  path?: string;
  error?: string;
}

export interface FolderTarget {
  kind: FolderKind;
  id: string;
  helperUrl: string;
  token: string;
  path: string;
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

export type FolderLaunchResult = { ok: true; path: string } | { ok: false; error: string };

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
  if (typeof data.token !== 'string' || !data.token.trim()) {
    return null;
  }
  return { available: true, helper_url: data.helper_url, token: data.token };
}

export function normalizeFolderInfo(data: any): FolderInfo | null {
  if (!data || typeof data !== 'object' || data.available !== true) {
    return null;
  }
  if (typeof data.path !== 'string' || !data.path.startsWith('/')) {
    return null;
  }
  return {
    available: true,
    folder: typeof data.folder === 'string' ? data.folder : undefined,
    relative_path: typeof data.relative_path === 'string' ? data.relative_path : undefined,
    path: data.path,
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
    if (!config || !config.helper_url || !config.token) {
      return null;
    }
    const infoResponse = await get(`/api/local-folder/${kind}/${encodeURIComponent(id)}/`);
    const info = normalizeFolderInfo(infoResponse.data);
    if (!info || !info.path) {
      return null;
    }
    return {
      kind,
      id,
      helperUrl: config.helper_url,
      token: config.token,
      path: info.path,
    };
  } catch (error) {
    return null;
  }
}

export async function launchFolder(
  helperUrl: string,
  token: string,
  kind: FolderKind,
  id: string,
  fetcher: FetchLike = defaultFetch
): Promise<FolderLaunchResult> {
  const base = helperUrl.replace(/\/+$/, '');
  let response;
  try {
    response = await fetcher(`${base}/open`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ kind, id }),
    });
  } catch (error) {
    return { ok: false, error: 'Local folder helper is not reachable.' };
  }
  let data: any;
  try {
    data = await response.json();
  } catch (error) {
    data = undefined;
  }
  if (!response.ok) {
    const message = data && typeof data.error === 'string' ? data.error : `Could not open folder (${response.status}).`;
    return { ok: false, error: message };
  }
  if (!data || data.opened !== true || typeof data.path !== 'string') {
    return { ok: false, error: 'Local folder helper returned an invalid response.' };
  }
  return { ok: true, path: data.path };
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
  const { show, launching, launchError, copied, className, onOpen, onCopy } = props;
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
      {launchError && (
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
  launching: boolean;
  launchError?: string;
  copied: boolean;
}

class FolderAction extends React.Component<Props, State> {
  private mounted = false;

  constructor(props: Props) {
    super(props);
    this.state = {
      target: undefined,
      launching: false,
      launchError: undefined,
      copied: false,
    };
  }

  componentDidMount(): void {
    this.mounted = true;
    void this.load();
  }

  componentDidUpdate(prevProps: Props): void {
    if (prevProps.kind !== this.props.kind || prevProps.id !== this.props.id) {
      this.setState({ target: undefined, launching: false, launchError: undefined, copied: false });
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
    this.setState({ target: target || undefined });
  };

  open = (): void => {
    void this.tryOpen();
  };

  tryOpen = async (): Promise<void> => {
    const target = this.state.target;
    if (!target || this.state.launching) {
      return;
    }
    this.setState({ launching: true, launchError: undefined, copied: false });
    const launcher =
      this.props.launch ||
      ((current: FolderTarget) => launchFolder(current.helperUrl, current.token, current.kind, current.id));
    let result: FolderLaunchResult;
    try {
      result = await launcher(target);
    } catch (error) {
      result = { ok: false, error: 'Could not open folder.' };
    }
    if (!this.mounted) {
      return;
    }
    if (result.ok) {
      this.setState({ launching: false });
    } else {
      this.setState({ launching: false, launchError: result.error });
    }
  };

  copy = (): void => {
    void this.tryCopy();
  };

  tryCopy = async (): Promise<void> => {
    const target = this.state.target;
    if (!target) {
      return;
    }
    try {
      await copyFolderPath(target.path);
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
    const { target, launching, launchError, copied } = this.state;
    return (
      <FolderActionView
        show={Boolean(target)}
        launching={launching}
        launchError={launchError}
        copied={copied}
        className={this.props.className}
        onOpen={this.open}
        onCopy={this.copy}
      />
    );
  }
}

export default FolderAction;
