import * as React from 'react';
import { Alert, Button, Spinner } from 'react-bootstrap';
import { RENDER_JOBS, RENDER_QUEUE } from '../Constants';
import { QueueState, RenderAction, RenderJob } from '../models/Render';
import { Separator, separatorLabelMap } from '../models/Separator';
import { SongData } from '../models/SongData';

const reasons: Record<string, string> = {
  manual: 'by you',
  interrupted: 'after interruption',
  queue: 'with queue',
  legacy: 'before checkpoint support',
  attention: 'needs attention',
};
const labels: Record<RenderAction, string> = {
  pause: 'Pause',
  resume: 'Resume',
  restart: 'Restart from beginning',
  cancel: 'Cancel',
};
export const changed = 'render-queue-changed';

export async function sendAction(path: string, generation?: string): Promise<QueueState> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ generation }),
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || 'Unable to update queue.');
  }
  window.dispatchEvent(new Event(changed));
  return result;
}

export class ReorderConflict extends Error {
  snapshot: QueueState;

  constructor(message: string, snapshot: QueueState) {
    super(message);
    this.snapshot = snapshot;
  }
}

export async function sendReorder(revision: number, jobs: string[]): Promise<QueueState> {
  const response = await fetch(RENDER_QUEUE + 'reorder/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ revision, jobs }),
  });
  const result = await response.json();
  if (!response.ok) {
    if (Array.isArray(result.jobs)) {
      throw new ReorderConflict(result.error || 'Queue changed.', result);
    }
    throw new Error(result.error || 'Unable to reorder queue.');
  }
  return result;
}

export function isReorderable(job: RenderJob): boolean {
  return job.status === 'Queued' || job.status === 'Paused';
}

export function describe(job: RenderJob): string {
  const reason = reasons[job.reason];
  const progress = job.total && job.status !== 'Completed' ? ' · ' + job.progress + '%' : '';
  return job.status + (reason && job.status === 'Paused' ? ' ' + reason : '') + progress;
}

export function formatDuration(seconds: number): string {
  const rounded = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  const pad = (value: number) => (value < 10 ? '0' + value : String(value));
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(secs)}` : `${minutes}:${pad(secs)}`;
}

export function formatTiming(job: RenderJob): string {
  const timing = job.timing;
  if (!timing) {
    return '';
  }
  const active = job.status === 'In Progress' || job.status === 'Pausing';
  if (!timing.elapsed_ms && !active) {
    return '';
  }
  const elapsed = 'Elapsed ' + formatDuration(timing.elapsed_ms / 1000);
  if (job.status === 'Completed' || timing.eta_state === 'complete' && job.status !== 'In Progress') {
    return elapsed;
  }
  if (timing.eta_state === 'estimated' && typeof timing.eta_seconds === 'number') {
    const eta = Math.max(1, Math.round(timing.eta_seconds));
    return `${elapsed} · ETA ~${formatDuration(eta)}`;
  }
  if (timing.eta_state === 'stage_estimated' && typeof timing.eta_seconds === 'number') {
    const eta = Math.max(1, Math.round(timing.eta_seconds));
    return `${elapsed} · Current stage ~${formatDuration(eta)} (overall ETA calculating)`;
  }
  if (timing.eta_state === 'calculating') {
    return `${elapsed} · ETA Calculating…`;
  }
  if (active || timing.elapsed_ms > 0) {
    return `${elapsed} · ETA Unavailable`;
  }
  return '';
}

function withoutTiming(jobs: RenderJob[]): unknown[] {
  return jobs.map(job => {
    const copy: RenderJob = { ...job };
    delete copy.timing;
    return copy;
  });
}

interface ControlProps {
  job: RenderJob;
  onCancel?: () => void;
}

export class RenderControls extends React.Component<ControlProps, { busy: boolean; message: string }> {
  state = { busy: false, message: '' };

  componentDidUpdate(previous: ControlProps): void {
    const { job } = this.props;
    const changedStatus = job.status !== 'Queued' && previous.job.status !== job.status;
    if (this.state.message && (previous.job.id !== job.id || changedStatus)) {
      this.setState({ message: '' });
    }
  }

  act = async (action: RenderAction): Promise<void> => {
    const { job, onCancel } = this.props;
    if (action === 'cancel' && onCancel) {
      return onCancel();
    }
    if (action === 'restart' && !window.confirm('Discard saved progress and start this render from the beginning?')) {
      return;
    }
    if (action === 'cancel' && !window.confirm('Cancel this render and remove its saved progress?')) {
      return;
    }
    this.setState({ busy: true, message: '' });
    try {
      const result = await sendAction(RENDER_JOBS + job.id + '/' + action + '/');
      const waiting = (action === 'resume' || action === 'restart') && result.paused;
      this.setState({ busy: false, message: waiting ? 'Queued. Waiting for Resume Queue.' : '' });
    } catch (error) {
      this.setState({ busy: false, message: String(error) });
    }
  };

  render(): JSX.Element {
    const { job } = this.props;
    const timing = formatTiming(job);
    return (
      <div>
        <div className="d-flex flex-wrap align-items-center">
          <small className="mr-2" title={'Queue position ' + job.sequence}>
            {describe(job)}{timing ? ' · ' + timing : ''}
          </small>
          {(this.state.busy || job.status === 'Pausing') && <Spinner size="sm" animation="border" />}
          {job.actions.map(action => (
            <Button
              key={action}
              size="sm"
              className="m-1"
              variant={action === 'cancel' ? 'outline-danger' : 'outline-primary'}
              disabled={this.state.busy}
              title={action === 'pause' && job.resumable ? 'Pause after the current batch' : labels[action]}
              onClick={() => this.act(action)}>
              {labels[action]}
            </Button>
          ))}
        </div>
        {(job.restart_required || (!job.resumable && job.status === 'In Progress')) && (
          <small className="d-block">Restarts from beginning</small>
        )}
        {(this.state.message || job.error) && (
          <small role="status" className="d-block">
            {this.state.message || job.error}
          </small>
        )}
      </div>
    );
  }
}

interface Props {
  songs?: SongData[];
  refresh: () => void;
}

interface State {
  queue?: QueueState;
  busy: boolean;
  error: string;
  announcement: string;
}

export default class RenderQueue extends React.Component<Props, State> {
  state: State = { busy: false, error: '', announcement: '' };
  timer?: number;
  serial = 0;
  dragging?: string;

  componentDidMount(): void {
    window.addEventListener(changed, this.reload);
    this.load();
  }

  componentWillUnmount(): void {
    this.serial++;
    window.clearTimeout(this.timer);
    window.removeEventListener(changed, this.reload);
  }

  reload = (): void => {
    this.props.refresh();
    this.load();
  };

  load = async (): Promise<void> => {
    const serial = ++this.serial;
    window.clearTimeout(this.timer);
    try {
      const response = await fetch(RENDER_QUEUE, { cache: 'no-store' });
      if (!response.ok) {
        throw new Error('Queue unavailable');
      }
      const queue: QueueState = await response.json();
      if (serial !== this.serial) {
        return;
      }
      const previous = this.state.queue;
      if (previous && JSON.stringify(withoutTiming(previous.jobs)) !== JSON.stringify(withoutTiming(queue.jobs))) {
        this.props.refresh();
      }
      this.setState({ queue, error: '' });
    } catch {
      if (serial === this.serial) {
        this.setState({ error: 'Unable to refresh the render queue. Retrying…' });
      }
    } finally {
      if (serial === this.serial) {
        this.timer = window.setTimeout(this.load, this.state.queue?.jobs.length ? 2000 : 8000);
      }
    }
  };

  toggle = async (queue: QueueState): Promise<void> => {
    this.setState({ busy: true });
    try {
      await sendAction(RENDER_QUEUE + (queue.paused ? 'resume/' : 'pause/'), queue.generation);
      this.setState({ busy: false });
    } catch (error) {
      this.setState({ busy: false, error: String(error) });
    }
  };

  label = (job: RenderJob): string => {
    const song = this.props.songs?.find(item => item.id === job.source);
    return '#' + job.sequence + (song?.title ? ' ' + song.title : '');
  };

  restoreFocus = (jobId: string, action: string): void => {
    if (typeof document === 'undefined') {
      return;
    }
    const selector = (name: string) =>
      `[data-reorder-job="${jobId}"][data-reorder-action="${name}"]`;
    const button = document.querySelector(selector(action)) as HTMLButtonElement | null;
    const target = (button && !button.disabled ? button :
      document.querySelector(selector('handle'))) as HTMLElement | null;
    if (target) {
      target.focus();
    }
  };

  reorder = async (jobId: string, targetIndex: number, action: string): Promise<void> => {
    const queue = this.state.queue;
    if (!queue) {
      return;
    }
    const eligible = queue.jobs.filter(isReorderable);
    const from = eligible.findIndex(job => job.id === jobId);
    if (from < 0 || targetIndex < 0 || targetIndex >= eligible.length || targetIndex === from) {
      return;
    }
    const ordered = eligible.slice();
    const [moved] = ordered.splice(from, 1);
    ordered.splice(targetIndex, 0, moved);
    const position = ordered.findIndex(job => job.id === jobId) + 1;
    this.setState({ busy: true, error: '' });
    try {
      const fresh = await sendReorder(queue.revision, ordered.map(job => job.id));
      this.setState({
        queue: fresh,
        busy: false,
        announcement: `Moved ${this.label(moved)} to position ${position} of ${ordered.length}.`,
      }, () => this.restoreFocus(jobId, action));
    } catch (error) {
      if (error instanceof ReorderConflict) {
        this.setState({ queue: error.snapshot, busy: false, error: error.message });
      } else {
        this.setState({ busy: false, error: String(error) });
      }
    }
  };

  drop = (target: RenderJob): void => {
    const queue = this.state.queue;
    const dragged = this.dragging;
    this.dragging = undefined;
    if (!queue || !dragged || dragged === target.id) {
      return;
    }
    const eligible = queue.jobs.filter(isReorderable);
    const from = eligible.findIndex(job => job.id === dragged);
    const over = eligible.findIndex(job => job.id === target.id);
    if (from < 0 || over < 0) {
      return;
    }
    const ordered = eligible.filter(job => job.id !== dragged);
    const insert = ordered.findIndex(job => job.id === target.id) + (from < over ? 1 : 0);
    ordered.splice(insert, 0, eligible[from]);
    this.reorder(dragged, ordered.findIndex(job => job.id === dragged), 'handle');
  };

  row = (job: RenderJob, reorderable: RenderJob[], index = -1): JSX.Element => {
    const song = this.props.songs?.find(item => item.id === job.source);
    const canReorder = index >= 0 && isReorderable(job);
    return (
      <div
        key={job.id}
        className="border-top py-2 d-flex flex-wrap justify-content-between align-items-center"
        onDragOver={event => {
          if (canReorder && this.dragging && this.dragging !== job.id) {
            event.preventDefault();
          }
        }}
        onDrop={event => {
          if (canReorder && this.dragging) {
            event.preventDefault();
            this.drop(job);
          }
        }}>
        <span className="d-flex align-items-center">
          {canReorder && (
            <span
              className="mr-2 text-muted"
              role="img"
              aria-label={'Drag to reorder ' + this.label(job)}
              data-reorder-job={job.id}
              data-reorder-action="handle"
              draggable
              style={{ cursor: 'grab' }}
              onDragStart={event => {
                this.dragging = job.id;
                event.dataTransfer.setData('text/plain', job.id);
                event.dataTransfer.effectAllowed = 'move';
              }}
              onDragEnd={() => { this.dragging = undefined; }}>
              ⋮⋮
            </span>
          )}
          #{job.sequence} {song?.title}{' '}
          <small>
            {separatorLabelMap[job.separator as Separator] || job.separator} · {job.kind}
          </small>
        </span>
        <span className="d-flex flex-wrap align-items-center">
          {canReorder && (
            <span className="d-flex align-items-center mr-1">
              <Button
                size="sm"
                variant="outline-secondary"
                className="mr-1 py-0"
                data-reorder-job={job.id}
                data-reorder-action="up"
                disabled={this.state.busy || index === 0}
                aria-label={'Move up ' + this.label(job)}
                onClick={() => this.reorder(job.id, index - 1, 'up')}>
                Move up
              </Button>
              <Button
                size="sm"
                variant="outline-secondary"
                className="py-0"
                data-reorder-job={job.id}
                data-reorder-action="down"
                disabled={this.state.busy || index === reorderable.length - 1}
                aria-label={'Move down ' + this.label(job)}
                onClick={() => this.reorder(job.id, index + 1, 'down')}>
                Move down
              </Button>
            </span>
          )}
          <RenderControls job={job} />
        </span>
      </div>
    );
  };

  render(): JSX.Element | null {
    const { queue, error, busy } = this.state;
    if (!queue) {
      return error ? <Alert variant="warning">{error}</Alert> : null;
    }
    const pending = queue.paused && queue.jobs.some(job => job.status === 'Pausing');
    const reorderable = queue.jobs.filter(isReorderable);
    return (
      <section className="my-3" aria-label="Render queue">
        <div className="d-flex align-items-center flex-wrap">
          <strong className="mr-2">Render queue</strong>
          <span className="mr-auto">
            {queue.paused ? 'Paused · ' : ''}
            {queue.jobs.length} unfinished
          </span>
          <Button
            size="sm"
            variant="outline-primary"
            disabled={busy || pending || (queue.paused && !queue.online)}
            onClick={() => this.toggle(queue)}>
            {queue.paused ? 'Resume Queue' : 'Pause Queue'}
          </Button>
        </div>
        {queue.recovered && (
          <Alert variant="warning" className="mt-2 mb-1">
            Previous queue recovered. Select Resume Queue to continue. Manually paused renders will stay paused.
          </Alert>
        )}
        {!queue.online && <small className="d-block">Waiting for the render worker.</small>}
        {error && <small role="alert" className="d-block">{error}</small>}
        <div className="sr-only" role="status" aria-live="polite">{this.state.announcement}</div>
        {this.props.songs && (queue.jobs.length > 0 || queue.history.length > 0) && (
          <details className="mt-1">
            <summary>Queue and recent renders</summary>
            {queue.jobs.map(job => this.row(job, reorderable, reorderable.findIndex(item => item.id === job.id)))}
            {queue.history.map(job => this.row(job, reorderable))}
          </details>
        )}
      </section>
    );
  }
}
