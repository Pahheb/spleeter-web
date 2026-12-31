import axios from 'axios';
import * as React from 'react';
import { Alert, Badge, Button, Form, Modal, ToggleButton, ToggleButtonGroup } from 'react-bootstrap';
import { ALLOWED_EXTENSIONS, DEFAULT_MODEL, DEFAULT_OUTPUT_FORMAT } from '../../Constants';
import { defaultDeformer, DeformerOptions } from '../../models/MusicParts';
import { labels, partsFor } from '../../models/PartId';
import { FissionOptions, InferencePrecision } from '../../models/Separator';
import SeparatorFormGroup from '../SongTable/Form/SeparatorFormGroup';
import {
  BatchItem,
  BatchKind,
  BatchResult,
  bindBatchRequest,
  buildBatchMixPayload,
  formatSkippedSummary,
  mergeBatchItems,
  mergeSkipped,
  runBatchQueue,
  selectBatchFiles,
  SkippedSummary,
} from './batch';

interface Props {
  refresh: () => void;
  onClose: () => void;
  onModeChange: (mode: 'single' | 'batch') => void;
  onBusyChange: (busy: boolean) => void;
}

interface State {
  kind: BatchKind;
  model: string;
  options: DeformerOptions;
  fission?: FissionOptions;
  precision: InferencePrecision | undefined;
  overlap?: number;
  randomShifts: number;
  outputFormat: number;
  selected: string[];
  items: BatchItem[];
  skipped: SkippedSummary;
  isSubmitting: boolean;
  errors: string[];
}

class BatchUpload extends React.Component<Props, State> {
  mounted = false;

  constructor(props: Props) {
    super(props);
    this.state = {
      kind: 'dynamic',
      model: DEFAULT_MODEL,
      options: defaultDeformer,
      fission: undefined,
      precision: undefined,
      overlap: undefined,
      randomShifts: 0,
      outputFormat: DEFAULT_OUTPUT_FORMAT,
      selected: [],
      items: [],
      skipped: { total: 0, counts: {} },
      isSubmitting: false,
      errors: [],
    };
  }

  componentDidMount(): void {
    this.mounted = true;
  }

  componentWillUnmount(): void {
    this.mounted = false;
    this.props.onBusyChange(false);
  }

  addFiles = (fileList: FileList | File[] | null): void => {
    if (!fileList) {
      return;
    }
    const files = Array.from(fileList as ArrayLike<File>);
    if (files.length === 0) {
      return;
    }
    const inputs = files.map((file, index) => ({
      file,
      path: (file as any).webkitRelativePath || file.name,
      index,
    }));
    const { accepted, skipped } = selectBatchFiles(inputs);
    this.setState(state => ({
      items: mergeBatchItems(state.items, accepted),
      skipped: mergeSkipped(state.skipped, skipped),
      errors: [],
    }));
  };

  onFileInputChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    this.addFiles(event.target.files);
    event.target.value = '';
  };

  onDrop = (event: React.DragEvent<HTMLDivElement>): void => {
    event.preventDefault();
    event.stopPropagation();
    if (this.state.isSubmitting) {
      return;
    }
    this.addFiles(event.dataTransfer.files);
  };

  onDragOver = (event: React.DragEvent<HTMLDivElement>): void => {
    event.preventDefault();
  };

  clearItems = (): void => {
    this.setState({ items: [], skipped: { total: 0, counts: {} }, errors: [] });
  };

  removeItem = (id: string): void => {
    if (this.state.isSubmitting) {
      return;
    }
    this.setState(state => ({
      items: state.items.filter(item => item.id !== id),
      errors: [],
    }));
  };

  handleKindChange = (kind: BatchKind): void => {
    this.setState({ kind, errors: [] });
  };

  handleModelChange = (
    newModel: string,
    options = defaultDeformer,
    fission?: FissionOptions,
    overlap?: number
  ): void => {
    const reset = newModel !== this.state.model || options.mode !== this.state.options.mode;
    const precision = newModel === this.state.model && !options.lowmem ? this.state.precision : undefined;
    this.setState({
      model: newModel,
      options,
      fission,
      overlap,
      precision,
      selected: reset ? [] : this.state.selected,
      errors: [],
    });
  };

  handleRandomShiftsChange = (randomShifts: number): void => {
    this.setState({ randomShifts });
  };

  handleOutputFormatChange = (outputFormat: number): void => {
    this.setState({ outputFormat });
  };

  handleCheckboxChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const { name, checked } = event.target;
    this.setState(({ selected }) => ({
      selected: checked ? [...selected, name] : selected.filter(part => part !== name),
      errors: [],
    }));
  };

  submitItem = async (item: BatchItem): Promise<BatchResult> => {
    if (!item.request) {
      throw new Error('Batch request settings were not captured.');
    }
    const data = new FormData();
    data.append('idempotency_key', item.key);
    data.append('kind', item.request.kind);
    data.append('config', JSON.stringify(item.request.config));
    data.append('file', item.file, item.name);
    const response = await axios.post<BatchResult>('/api/batch/items/', data);
    return response.data;
  };

  onSubmit = async (): Promise<void> => {
    const eligible = this.getRemainingItems();
    if (this.state.isSubmitting || eligible.length === 0 || !this.isConfigValid()) {
      return;
    }
    const { kind, config } = buildBatchMixPayload(this.state);
    const requestItems = this.state.items.map(item =>
      item.state === 'success' ? item : bindBatchRequest(item, kind, config)
    );
    this.setState({ isSubmitting: true, errors: [], items: requestItems });
    this.props.onBusyChange(true);
    try {
      const finalItems = await runBatchQueue<BatchItem>(
        requestItems,
        item => this.submitItem(item),
        (id, patch) => {
          if (!this.mounted) {
            return;
          }
          this.setState(state => ({
            items: state.items.map(item => (item.id === id ? { ...item, ...patch } : item)),
          }));
        },
        () => !this.mounted
      );
      if (this.mounted && finalItems.some(item => item.state === 'success')) {
        this.props.refresh();
      }
    } finally {
      if (this.mounted) {
        this.setState({ isSubmitting: false });
        this.props.onBusyChange(false);
      }
    }
  };

  getRemainingItems(): BatchItem[] {
    return this.state.items.filter(item => item.state !== 'success');
  }

  isConfigValid(): boolean {
    const { kind, model, options, selected, fission } = this.state;
    if (kind === 'static') {
      if (model === 'stem_fission_dereverb') {
        return false;
      }
      const available = partsFor(model, options.mode);
      return selected.length > 0 && selected.length < available.length;
    }
    if (model === 'stem_fission_dereverb') {
      return fission?.input === 'isolated';
    }
    return true;
  }

  renderStatus(item: BatchItem): JSX.Element {
    if (item.state === 'submitting') {
      return <Badge variant="info">Uploading…</Badge>;
    }
    if (item.state === 'success') {
      return <Badge variant="success">Done</Badge>;
    }
    if (item.state === 'error') {
      return <Badge variant="danger">Failed</Badge>;
    }
    return <Badge variant="secondary">Pending</Badge>;
  }

  render(): JSX.Element {
    const {
      kind,
      model,
      options,
      selected,
      items,
      skipped,
      isSubmitting,
      errors,
    } = this.state;
    const remaining = this.getRemainingItems();
    const succeeded = items.filter(item => item.state === 'success').length;
    const failed = items.filter(item => item.state === 'error').length;
    const pending = items.filter(item => item.state === 'pending').length;
    const attempted = succeeded + failed;
    const available = partsFor(model, options.mode);
    const allChecked = selected.length === available.length;
    const noneChecked = selected.length === 0;
    const slowCpuModel = model === 'deformer' || model.startsWith('bs_roformer') || model.startsWith('stem_fission_');
    const skippedText = formatSkippedSummary(skipped);
    const folderProps: any = { webkitdirectory: '', directory: '' };
    let submitLabel = 'Submit batch';
    if (isSubmitting) {
      submitLabel = 'Submitting…';
    } else if (remaining.length === 0 && items.length > 0) {
      submitLabel = 'All submitted';
    } else if (failed > 0 && pending === 0) {
      submitLabel = `Retry failed (${failed})`;
    } else if (attempted > 0) {
      submitLabel = `Submit remaining (${remaining.length})`;
    }
    const canSubmit = !isSubmitting && items.length > 0 && remaining.length > 0 && this.isConfigValid();
    const staticDereverb = kind === 'static' && model === 'stem_fission_dereverb';
    const missingDereverbInput = kind === 'dynamic' && model === 'stem_fission_dereverb' && this.state.fission?.input !== 'isolated';

    return (
      <>
        <Modal.Header closeButton>
          <Modal.Title>Batch upload files or folder</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <div className="mb-3">
            <ToggleButtonGroup
              type="radio"
              name="upload-mode"
              value="batch"
              onChange={(value: 'single' | 'batch') => {
                if (!isSubmitting) {
                  this.props.onModeChange(value);
                }
              }}>
              <ToggleButton variant="outline-secondary" value="single" disabled={isSubmitting}>
                Single song or YouTube
              </ToggleButton>
              <ToggleButton variant="outline-secondary" value="batch" disabled={isSubmitting}>
                Batch files or folder
              </ToggleButton>
            </ToggleButtonGroup>
          </div>
          {errors.length > 0 && (
            <Alert variant="danger">
              {errors.map((value, index) => (
                <div key={index}>{value}</div>
              ))}
            </Alert>
          )}
          {items.some(item => item.state === 'error' && item.request) && (
            <small className="d-block mb-2">
              Failed files reuse their original settings while retrying. Use Remove failed file, change the settings,
              then re-add the file. Successful rows remain in the list.
            </small>
          )}
          <div className="batch-dropzone" onDrop={this.onDrop} onDragOver={this.onDragOver}>
            <p className="mb-2">Drag and drop audio files here, or choose files or a folder.</p>
            <label className="btn btn-outline-primary mr-2 mb-0">
              Choose files
              <input
                type="file"
                multiple
                accept={ALLOWED_EXTENSIONS.join(',')}
                className="d-none"
                disabled={isSubmitting}
                onChange={this.onFileInputChange}
              />
            </label>
            <label className="btn btn-outline-secondary mb-0">
              Choose folder
              <input
                type="file"
                multiple
                {...folderProps}
                accept={ALLOWED_EXTENSIONS.join(',')}
                className="d-none"
                disabled={isSubmitting}
                onChange={this.onFileInputChange}
              />
            </label>
            <small className="form-text text-muted mt-2">
              Folder paths are used for display and ordering. Supported formats: {ALLOWED_EXTENSIONS.join(', ')}. Each
              file is validated again by the server.
            </small>
          </div>
          {skippedText && (
            <Alert variant="warning" className="mt-3 mb-0">
              {skippedText}
            </Alert>
          )}
          {items.length > 0 && (
            <div className="mt-3">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <strong>{items.length} selected</strong>
                <Button size="sm" variant="link" disabled={isSubmitting} onClick={this.clearItems}>
                  Clear list
                </Button>
              </div>
              <ul className="list-group batch-file-list">
                {items.map(item => (
                  <li key={item.id} className="list-group-item d-flex justify-content-between align-items-start">
                    <div className="text-break mr-2">
                      <div>{item.path}</div>
                      {item.state === 'error' && <small className="text-danger">{item.error}</small>}
                      {item.state === 'success' && item.result && (
                        <small className="text-muted">
                          {item.result.artist} - {item.result.title} · {item.result.status}
                        </small>
                      )}
                    </div>
                    <div className="flex-shrink-0 d-flex align-items-center">
                      {item.state === 'error' && (
                        <Button
                          size="sm"
                          variant="outline-danger"
                          className="mr-2"
                          disabled={isSubmitting}
                          aria-label={`Remove failed file ${item.name}`}
                          onClick={() => this.removeItem(item.id)}>
                          Remove failed file
                        </Button>
                      )}
                      {this.renderStatus(item)}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {attempted > 0 && !isSubmitting && (
            <Alert variant={failed > 0 ? 'warning' : 'success'} className="mt-3 mb-0">
              Batch summary: {succeeded} succeeded, {failed} failed.
              {failed > 0 ? ' Use Retry failed to resubmit only the failed items.' : ''}
            </Alert>
          )}
          <hr />
          <Form>
            <Form.Group>
              <Form.Label>Mix type</Form.Label>
              <div>
                <ToggleButtonGroup
                  type="radio"
                  name="batch-kind"
                  value={kind}
                  onChange={(value: BatchKind) => this.handleKindChange(value)}>
                  <ToggleButton id="batch-kind-static" variant="outline-secondary" value="static" disabled={isSubmitting}>
                    Static mix
                  </ToggleButton>
                  <ToggleButton
                    id="batch-kind-dynamic"
                    variant="outline-secondary"
                    value="dynamic"
                    disabled={isSubmitting}>
                    Dynamic mix
                  </ToggleButton>
                </ToggleButtonGroup>
              </div>
            </Form.Group>
            <SeparatorFormGroup
              batch
              className="mt-3 mb-0"
              handleModelChange={this.handleModelChange}
              handleRandomShiftsChange={this.handleRandomShiftsChange}
              handleOutputFormatChange={this.handleOutputFormatChange}
              precision={this.state.precision}
              handlePrecisionChange={precision => this.setState({ precision })}
            />
            {kind === 'static' && (
              <Form.Group className="mt-3">
                <Form.Label>Parts to keep (applies to every file):</Form.Label>
                <div className="ml-3">
                  {available.map(key => (
                    <Form.Group key={key} controlId={`batch-${key}-checkbox`} className="mb-0">
                      <Form.Check
                        type="checkbox"
                        name={key}
                        checked={selected.includes(key)}
                        label={
                          key === 'other' && model !== 'deformer' && !model.startsWith('stem_fission_')
                            ? 'Accompaniment'
                            : labels[key]
                        }
                        onChange={this.handleCheckboxChange}
                        className="capitalize"
                      />
                    </Form.Group>
                  ))}
                </div>
              </Form.Group>
            )}
          </Form>
          {kind === 'static' && staticDereverb && (
            <Alert variant="danger" className="mt-3 mb-0">
              Dereverb is only available for dynamic mixes.
            </Alert>
          )}
          {kind === 'static' && allChecked && (
            <Alert variant="warning" className="mt-3 mb-0">
              You must leave at least one part unchecked.
            </Alert>
          )}
          {kind === 'static' && noneChecked && (
            <Alert variant="warning" className="mt-3 mb-0">
              You must check at least one part.
            </Alert>
          )}
          {kind === 'dynamic' && missingDereverbInput && (
            <Alert variant="warning" className="mt-3 mb-0">
              Choose the isolated vocal input for the uploaded files.
            </Alert>
          )}
          {slowCpuModel && (
            <Alert variant="warning" className="mt-3 mb-0">
              This model has very long CPU separation times.
            </Alert>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button variant="outline-danger" disabled={isSubmitting} onClick={this.props.onClose}>
            Close
          </Button>
          <Button variant="primary" disabled={!canSubmit} onClick={this.onSubmit}>
            {submitLabel}
          </Button>
        </Modal.Footer>
      </>
    );
  }
}

export default BatchUpload;
