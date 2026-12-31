import * as React from 'react';
import { Button, ButtonGroup } from 'react-bootstrap';
import { Clipboard, Folder2Open } from 'react-bootstrap-icons';
import { FolderAction, FolderKind, folderRequest, folderSessionChanged, hasFolderSession } from './localFolderSession';

interface Props {
  kind: FolderKind;
  id: string;
}

interface State {
  busy: boolean;
  status: string;
  path?: string;
}

export default class ResultFolderButton extends React.Component<Props, State> {
  state: State = { busy: false, status: '' };
  private mounted = false;
  private request = 0;

  componentDidMount(): void {
    this.mounted = true;
    window.addEventListener(folderSessionChanged, this.sessionChanged);
  }

  componentWillUnmount(): void {
    this.mounted = false;
    window.removeEventListener(folderSessionChanged, this.sessionChanged);
  }

  private sessionChanged = (): void => {
    this.request++;
    this.setState({ busy: false, status: '', path: undefined });
  };

  private act = async (action: FolderAction): Promise<void> => {
    const request = ++this.request;
    const current = () => this.mounted && this.request === request;
    this.setState({ busy: true, status: '', path: undefined });
    try {
      const result = await folderRequest(this.props.kind, this.props.id, action);
      if (!result || !current()) {
        return;
      }
      if (action === 'open' && result.opened) {
        this.setState({ status: 'Opened separation folder.' });
      } else if (action === 'copy') {
        try {
          await navigator.clipboard.writeText(result.path);
          if (current()) this.setState({ status: 'Folder path copied.' });
        } catch {
          if (current()) this.setState({ status: 'Select the folder path to copy it.', path: result.path });
        }
      } else {
        this.setState({ status: 'The file manager could not open this folder.', path: result.path });
      }
    } catch (error) {
      if (current()) this.setState({ status: error instanceof Error ? error.message : 'Local folder helper unavailable.' });
    } finally {
      if (current()) this.setState({ busy: false });
    }
  };

  render(): JSX.Element | null {
    if (!hasFolderSession()) {
      return null;
    }
    const { busy, status, path } = this.state;
    return (
      <div className="ml-1 d-inline-block align-middle">
        <ButtonGroup size="sm">
          <Button variant="outline-secondary" title="Open in File Explorer" aria-label="Open in File Explorer"
            disabled={busy} onClick={() => this.act('open')}><Folder2Open /></Button>
          <Button variant="outline-secondary" title="Copy Folder Path" aria-label="Copy Folder Path"
            disabled={busy} onClick={() => this.act('copy')}><Clipboard /></Button>
        </ButtonGroup>
        <small className="d-block" role="status">{status}</small>
        {path && <input className="form-control form-control-sm" value={path} readOnly aria-label="Folder path"
          onFocus={event => event.currentTarget.select()} />}
      </div>
    );
  }
}
