import { ALLOWED_EXTENSIONS } from '../../Constants';
import { DeformerOptions } from '../../models/MusicParts';
import { FissionOptions, InferencePrecision } from '../../models/Separator';

export type BatchKind = 'static' | 'dynamic';

export interface BatchResult {
  source_file: string;
  source_track: string;
  mix_type: BatchKind;
  mix: string;
  render: string;
  status: string;
  artist: string;
  title: string;
  replayed?: boolean;
}

export interface BatchRequestIdentity {
  kind: BatchKind;
  config: Record<string, any>;
}

export interface SkippedSummary {
  total: number;
  counts: Record<string, number>;
}

export interface RawBatchInput {
  file: any;
  path?: string;
  index?: number;
}

export interface SelectedBatchFile {
  file: any;
  path: string;
  name: string;
  size: number;
  lastModified: number;
  order: number;
}

export interface BatchItem {
  id: string;
  key: string;
  file: any;
  path: string;
  name: string;
  size: number;
  lastModified: number;
  order: number;
  state: 'pending' | 'submitting' | 'success' | 'error';
  request?: BatchRequestIdentity;
  result?: BatchResult;
  error?: string;
}

export interface BatchConfigState {
  kind: BatchKind;
  model: string;
  options: DeformerOptions;
  fission?: FissionOptions;
  precision?: InferencePrecision;
  overlap?: number;
  randomShifts: number;
  outputFormat: number;
  selected: string[];
}

function compareStrings(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

export function extensionOf(name: string): string {
  const index = name.lastIndexOf('.');
  return index > 0 ? name.slice(index).toLowerCase() : '';
}

export function isAllowedAudio(name: string, allowed: string[] = ALLOWED_EXTENSIONS): boolean {
  return allowed.includes(extensionOf(name));
}

export function compareBatchFiles(a: SelectedBatchFile, b: SelectedBatchFile): number {
  return (
    compareStrings(a.path, b.path) ||
    compareStrings(a.name, b.name) ||
    a.size - b.size ||
    a.lastModified - b.lastModified ||
    a.order - b.order
  );
}

export function selectBatchFiles(
  inputs: RawBatchInput[],
  allowed: string[] = ALLOWED_EXTENSIONS
): { accepted: SelectedBatchFile[]; skipped: SkippedSummary } {
  const accepted: SelectedBatchFile[] = [];
  const counts: Record<string, number> = {};
  let total = 0;
  inputs.forEach((input, position) => {
    const file = input.file || {};
    const name = typeof file.name === 'string' ? file.name : '';
    const extension = extensionOf(name);
    if (!allowed.includes(extension)) {
      const type = extension || '(no extension)';
      counts[type] = (counts[type] || 0) + 1;
      total += 1;
      return;
    }
    const path = input.path || file.webkitRelativePath || name;
    accepted.push({
      file,
      path,
      name,
      size: Number(file.size) || 0,
      lastModified: Number(file.lastModified) || 0,
      order: typeof input.index === 'number' ? input.index : position,
    });
  });
  accepted.sort(compareBatchFiles);
  return { accepted, skipped: { total, counts } };
}

export function mergeSkipped(first: SkippedSummary, second: SkippedSummary): SkippedSummary {
  const counts: Record<string, number> = { ...first.counts };
  Object.keys(second.counts).forEach(key => {
    counts[key] = (counts[key] || 0) + second.counts[key];
  });
  return { total: first.total + second.total, counts };
}

export function formatSkippedSummary(skipped: SkippedSummary): string {
  if (!skipped || !skipped.total) {
    return '';
  }
  const details = Object.keys(skipped.counts)
    .sort(compareStrings)
    .map(type => `${type} (${skipped.counts[type]})`);
  return `Skipped ${skipped.total} unsupported ${skipped.total === 1 ? 'file' : 'files'}: ${details.join(', ')}`;
}

export function newIdempotencyKey(): string {
  const cryptoApi = typeof crypto !== 'undefined' ? (crypto as any) : undefined;
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return cryptoApi.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (cryptoApi && typeof cryptoApi.getRandomValues === 'function') {
    cryptoApi.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  const token = Array.from(bytes)
    .map(value => value.toString(16).padStart(2, '0'))
    .join('');
  return `${token}-${Date.now().toString(36)}`;
}

function fileIdentity(file: { path: string; name: string; size: number; lastModified: number }): string {
  return [file.path, file.name, file.size, file.lastModified].join('\u0000');
}

export function mergeBatchItems(
  existing: BatchItem[],
  accepted: SelectedBatchFile[],
  makeKey: () => string = newIdempotencyKey
): BatchItem[] {
  const known: Record<string, boolean> = {};
  existing.forEach(item => {
    known[fileIdentity(item)] = true;
  });
  const nextOrder = existing.reduce((max, item) => Math.max(max, item.order), -1) + 1;
  const merged = existing.slice();
  accepted.forEach(file => {
    const identity = fileIdentity(file);
    if (known[identity]) {
      return;
    }
    known[identity] = true;
    const key = makeKey();
    merged.push({
      id: key,
      key,
      file: file.file,
      path: file.path,
      name: file.name,
      size: file.size,
      lastModified: file.lastModified,
      order: nextOrder + file.order,
      state: 'pending',
    });
  });
  merged.sort(compareBatchFiles);
  return merged;
}

export function bindBatchRequest(
  item: BatchItem,
  kind: BatchKind,
  config: Record<string, any>
): BatchItem {
  if (item.request) {
    return item;
  }
  return {
    ...item,
    request: { kind, config: JSON.parse(JSON.stringify(config)) },
  };
}

export function batchErrorMessage(error: any): string {
  const data = error && error.response && error.response.data;
  if (data) {
    if (Array.isArray(data.errors) && data.errors.length > 0) {
      return data.errors.join('; ');
    }
    if (typeof data.error === 'string') {
      return data.error;
    }
    if (typeof data.detail === 'string') {
      return data.detail;
    }
  }
  if (error && typeof error.message === 'string' && error.message) {
    return error.message;
  }
  return 'Upload failed.';
}

export async function runBatchQueue<T extends BatchItem>(
  items: T[],
  submit: (item: T) => Promise<BatchResult>,
  update: (id: string, patch: Partial<T>) => void,
  cancelled: () => boolean = () => false
): Promise<T[]> {
  const snapshot = items.map(item => ({ ...item }));
  for (const item of snapshot) {
    if (cancelled()) {
      break;
    }
    if (item.state === 'success') {
      continue;
    }
    const submitting = { state: 'submitting', error: undefined } as Partial<T>;
    Object.assign(item, submitting);
    update(item.id, submitting);
    try {
      const result = await submit(item);
      const success = { state: 'success', result, error: undefined } as Partial<T>;
      Object.assign(item, success);
      update(item.id, success);
    } catch (error) {
      const failure = { state: 'error', error: batchErrorMessage(error) } as Partial<T>;
      Object.assign(item, failure);
      update(item.id, failure);
    }
  }
  return snapshot;
}

export function buildBatchMixPayload(state: BatchConfigState): {
  kind: BatchKind;
  config: Record<string, any>;
} {
  const config: Record<string, any> = {
    inference_precision: state.precision,
    separator: state.model,
    separator_args:
      state.fission ||
      (state.model === 'deformer'
        ? state.options
        : {
            overlap: state.overlap,
            random_shifts: state.model.startsWith('bs_roformer') ? undefined : state.randomShifts,
          }),
    bitrate: state.outputFormat,
  };
  if (state.kind === 'static') {
    config.parts = state.selected;
  }
  return { kind: state.kind, config };
}
