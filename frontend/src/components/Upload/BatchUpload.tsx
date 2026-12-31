import * as React from 'react';
import { Alert, Button, Form, Modal } from 'react-bootstrap';
import { ALLOWED_EXTENSIONS, DEFAULT_MODEL, DEFAULT_OUTPUT_FORMAT } from '../../Constants';
import { defaultDeformer, DeformerOptions } from '../../models/MusicParts';
import { labels, partsFor } from '../../models/PartId';
import { FissionOptions, InferencePrecision } from '../../models/Separator';
import { SongData } from '../../models/SongData';
import { changed } from '../RenderQueue';
import SeparatorFormGroup from '../SongTable/Form/SeparatorFormGroup';

type MixKind = 'static' | 'dynamic';

interface Options {
  separator: string;
  separator_args: DeformerOptions | FissionOptions | { overlap?: number; random_shifts?: number };
  bitrate: number;
  inference_precision?: InferencePrecision;
  parts?: string[];
}

interface RequestSettings {
  kind: MixKind;
  options: Options;
}

interface Item {
  key: string;
  file: File;
  path: string;
  done?: boolean;
  error?: string;
  retry?: RequestSettings;
}

interface State {
  items: Item[];
  skipped: number;
  busy: boolean;
  kind: MixKind;
  model: string;
  deformer: DeformerOptions;
  fission?: FissionOptions;
  precision?: InferencePrecision;
  overlap?: number;
  shifts: number;
  bitrate: number;
  parts: string[];
}

function itemKey(): string {
  const values = window.crypto.getRandomValues(new Uint8Array(16));
  values[6] = (values[6] & 15) | 64;
  values[8] = (values[8] & 63) | 128;
  const hex = Array.from(values, value => value.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

export function selectAudio(files: Iterable<File>): { files: File[]; skipped: number } {
  const selected = Array.from(files);
  const supported = selected.filter(file => ALLOWED_EXTENSIONS.some(ext => file.name.toLowerCase().endsWith(ext)));
  return { files: supported, skipped: selected.length - supported.length };
}

const filePath = (file: File): string => file.webkitRelativePath || file.name;
export const sortItems = (items: Item[]): Item[] =>
  [...items].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));

function errorText(body: Record<string, unknown> | null, status: number): string {
  if (typeof body?.error === 'string') {
    return body.error;
  }
  if (body && status < 500) {
    const issues = Object.values(body)
      .reduce<unknown[]>((messages, value) => messages.concat(value), [])
      .filter(value => typeof value === 'string');
    if (issues.length) {
      return issues.join(' ');
    }
  }
  return 'Upload failed (HTTP ' + status + ').';
}

export async function uploadItems(items: Item[], settings: RequestSettings, update: (item: Item) => void): Promise<void> {
  for (const item of items) {
    if (item.done) {
      continue;
    }
    const request = item.retry || settings;
    const body = new FormData();
    body.append('key', item.key);
    body.append('kind', request.kind);
    body.append('options', JSON.stringify(request.options));
    body.append('file', item.file);
    try {
      const response = await fetch('/api/render-batch/item/', { method: 'POST', body });
      if (response.ok) {
        update({ ...item, done: true, error: undefined, retry: undefined });
      } else {
        const payload = await response.json().catch(() => null);
        const uncertain = response.status >= 500 || response.status === 408 || response.status === 409;
        update({ ...item, error: errorText(payload, response.status), retry: uncertain ? request : undefined });
      }
    } catch {
      update({ ...item, error: 'Connection lost. Retry to confirm this submission.', retry: request });
    }
  }
}

// A newly uploaded file has no existing mixes. Dereverb can only select the uploaded isolated vocal itself.
const uploadedVocals = { is_youtube: false, static: [], dynamic: [] } as unknown as SongData;

export default class BatchUpload extends React.Component<{ close: () => void; refresh: () => void }, State> {
  state: State = {
    items: [], skipped: 0, busy: false, kind: 'dynamic', model: DEFAULT_MODEL,
    deformer: defaultDeformer, shifts: 0, bitrate: DEFAULT_OUTPUT_FORMAT, parts: [],
  };
  private submitting = false;
  private folderSupported = 'webkitdirectory' in document.createElement('input');

  private add = (files: Iterable<File>): void => {
    const selected = selectAudio(files);
    this.setState(previous => {
      const items = [...previous.items];
      for (const file of selected.files) {
        const path = filePath(file);
        // Keep distinct entries when the browser supplies different folder paths or file metadata.
        if (!items.some(item => item.path === path && item.file === file)) {
          items.push({ key: itemKey(), file, path });
        }
      }
      return { items: sortItems(items), skipped: previous.skipped + selected.skipped };
    });
  };

  private onSelect = (event: React.ChangeEvent<HTMLInputElement>): void => {
    if (event.currentTarget.files) {
      this.add(Array.from(event.currentTarget.files));
    }
    event.currentTarget.value = '';
  };

  private settings = (): RequestSettings => {
    const { kind, model, deformer, fission, precision, overlap, shifts, bitrate, parts } = this.state;
    const separator_args = fission || (model === 'deformer' ? deformer : {
      overlap, random_shifts: model.startsWith('bs_roformer') ? undefined : shifts,
    });
    return { kind, options: { separator: model, separator_args, bitrate, inference_precision: precision,
      parts: kind === 'static' ? parts : undefined } };
  };

  private submit = async (): Promise<void> => {
    if (this.submitting) {
      return;
    }
    this.submitting = true;
    const { items } = this.state;
    const settings = this.settings();
    this.setState({ busy: true });
    try {
      await uploadItems(items, settings, result => this.setState(previous => ({
        items: previous.items.map(item => item.key === result.key ? result : item),
      })));
    } finally {
      this.submitting = false;
      this.setState({ busy: false });
      window.dispatchEvent(new Event(changed));
      this.props.refresh();
    }
  };

  render(): JSX.Element {
    const { busy, items, skipped, kind, model, precision, parts, deformer } = this.state;
    const available = partsFor(model, deformer.mode);
    const invalidStatic = kind === 'static' && (!parts.length || parts.length === available.length);
    const pending = items.filter(item => !item.done);
    const canSubmit = pending.length > 0 && (!invalidStatic || pending.every(item => item.retry));
    return (
      <>
        <Modal.Header closeButton={!busy}><Modal.Title>Upload and render a batch</Modal.Title></Modal.Header>
        <Modal.Body>
          <fieldset disabled={busy}>
            <div className="border rounded p-3" onDragOver={event => event.preventDefault()} onDrop={event => {
              event.preventDefault();
              if (!busy) this.add(Array.from(event.dataTransfer.files));
            }}>
              <p>Drop audio files here or choose files.</p>
              <Form.Group controlId="batch-files">
                <Form.Label>Audio files</Form.Label>
                <Form.Control type="file" multiple accept={ALLOWED_EXTENSIONS.join(',')} onChange={this.onSelect} />
              </Form.Group>
              {this.folderSupported && (
                <Form.Group controlId="batch-folder" className="mb-0">
                  <Form.Label>Audio folder</Form.Label>
                  <input id="batch-folder" className="form-control-file" type="file" multiple ref={input => {
                    input?.setAttribute('webkitdirectory', '');
                  }} onChange={this.onSelect} />
                </Form.Group>
              )}
            </div>
            {skipped > 0 && <Alert variant="warning" className="mt-2">{skipped} unsupported file(s) skipped.</Alert>}
            <ul className="list-unstyled mt-2" aria-live="polite">
              {items.map(item => (
                <li key={item.key} className="d-flex align-items-center justify-content-between">
                  <span>{item.path}{item.done ? ' · Submitted' : item.error ? ' · ' + item.error : ''}</span>
                  {!item.done && !item.retry && (
                    <Button size="sm" variant="link" aria-label={'Remove ' + item.path} onClick={() =>
                      this.setState(previous => ({ items: previous.items.filter(row => row.key !== item.key) }))}>
                      Remove
                    </Button>
                  )}
                </li>
              ))}
            </ul>
            <Form.Group controlId="batch-mix-type">
              <Form.Label>Mix type</Form.Label>
              <Form.Control as="select" value={kind} onChange={(event: React.ChangeEvent<HTMLSelectElement>) => {
                const next = event.target.value as MixKind;
                this.setState({ kind: next });
              }}>
                <option value="dynamic">Dynamic stems</option>
                <option value="static" disabled={model === 'stem_fission_dereverb'}>Static mix</option>
              </Form.Control>
            </Form.Group>
            <SeparatorFormGroup className="mb-2" precision={precision} vocalTrack={uploadedVocals}
              handleModelChange={(next, options = defaultDeformer, fission, overlap) =>
                this.setState(previous => ({
                  model: next, deformer: options, fission, overlap,
                  kind: next === 'stem_fission_dereverb' ? 'dynamic' : previous.kind,
                  parts: next === previous.model && options.mode === previous.deformer.mode ? previous.parts : [],
                }))}
              handlePrecisionChange={value => this.setState({ precision: value })}
              handleRandomShiftsChange={shifts => this.setState({ shifts })}
              handleOutputFormatChange={bitrate => this.setState({ bitrate })} />
            {kind === 'static' && (
              <Form.Group>
                <Form.Label>Parts to keep</Form.Label>
                {available.map(part => (
                  <Form.Check key={part} id={'batch-' + part} label={labels[part]} checked={parts.includes(part)}
                    onChange={(event: React.ChangeEvent<HTMLInputElement>) => {
                      const checked = event.currentTarget.checked;
                      this.setState(previous => ({
                        parts: checked ? [...previous.parts, part] : previous.parts.filter(value => value !== part),
                      }));
                    }} />
                ))}
              </Form.Group>
            )}
          </fieldset>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="outline-secondary" disabled={busy} onClick={this.props.close}>Close</Button>
          <Button disabled={busy || !canSubmit} onClick={this.submit}>
            {busy ? 'Submitting…' : pending.some(item => item.error) ? 'Retry pending files' : 'Submit batch'}
          </Button>
        </Modal.Footer>
      </>
    );
  }
}
