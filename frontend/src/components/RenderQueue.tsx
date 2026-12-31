import * as React from 'react';
import { Alert, Button, Spinner } from 'react-bootstrap';
import { RENDER_JOBS, RENDER_QUEUE } from '../Constants';
import { QueueState, RenderAction, RenderJob } from '../models/Render';
import { Separator, separatorLabelMap } from '../models/Separator';
import { SongData } from '../models/SongData';

const canReorder = (job: RenderJob): boolean => job.status === 'Queued' || job.status === 'Paused';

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

function formatTime(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remainder = seconds % 60;
  return (hours ? hours + 'h ' : '') + (minutes || hours ? minutes + 'm ' : '') + remainder + 's';
}

export function describe(job: RenderJob): string {
  const reason = reasons[job.reason];
  const progress = job.total && job.status !== 'Completed' ? ' · ' + job.progress + '%' : '';
  const elapsed = job.elapsed_seconds == null ? '' : ' · ' + formatTime(job.elapsed_seconds) + ' elapsed';
  const eta = job.status !== 'In Progress'
    ? ''
    : job.remaining_seconds == null
      ? ' · ETA unavailable'
      : ' · About ' + formatTime(Math.ceil(job.remaining_seconds / 5) * 5) + ' left';
  return job.status + (reason && job.status === 'Paused' ? ' ' + reason : '') + progress + elapsed + eta;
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
    return (
      <div>
        <div className="d-flex flex-wrap align-items-center">
          <small className="mr-2" title={'Render #' + job.sequence}>
            {describe(job)}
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
  announcement?: string;
  busy: boolean;
  error: string;
}

export default class RenderQueue extends React.Component<Props, State> {
  state: State = { busy: false, error: '' };
  timer?: number;
  serial = 0;
  private dragging?: string;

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
      const projection = (state: QueueState) => state.jobs.map(
        ({ elapsed_seconds, remaining_seconds, ...job }) => job
      );
      if (previous && JSON.stringify(projection(previous)) !== JSON.stringify(projection(queue))) {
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

  move = async (id: string, target: string): Promise<void> => {
    const { queue, busy } = this.state;
    if (!queue || busy || id === target) {
      return;
    }
    const ids = queue.jobs.filter(canReorder).map(job => job.id);
    const from = ids.indexOf(id);
    const to = ids.indexOf(target);
    if (from < 0 || to < 0) {
      return;
    }
    ids.splice(from, 1);
    ids.splice(to, 0, id);
    this.serial++;
    window.clearTimeout(this.timer);
    this.setState({ busy: true, error: '', announcement: '' });
    try {
      const response = await fetch(RENDER_QUEUE + 'reorder/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids, order_revision: queue.order_revision }),
      });
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || 'Unable to reorder renders.');
      }
      this.setState({ queue: result, announcement: 'Render moved to position ' + (to + 1) + '.' });
    } catch (error) {
      this.setState({ announcement: String(error) });
    } finally {
      this.setState({ busy: false });
      this.load();
    }
  };

  row = (job: RenderJob): JSX.Element => {
    const song = this.props.songs?.find(item => item.id === job.source);
    const waiting = this.state.queue?.jobs.filter(canReorder) || [];
    const index = waiting.findIndex(item => item.id === job.id);
    const { busy } = this.state;
    return (
      <div key={job.id} className="border-top py-2 d-flex flex-wrap justify-content-between align-items-center"
        onDragOver={event => {
          if (index >= 0 && this.dragging && !busy) {
            event.preventDefault();
          }
        }}
        onDrop={event => {
          if (index >= 0 && this.dragging) {
            event.preventDefault();
            void this.move(this.dragging, job.id);
            this.dragging = undefined;
          }
        }}>
        <span>
          {index >= 0 && (
            <>
              <span className="mr-2" title="Drag to reorder" aria-hidden="true" draggable={!busy}
                onDragStart={event => {
                  this.dragging = job.id;
                  event.dataTransfer.setData('text/plain', job.id);
                  event.dataTransfer.effectAllowed = 'move';
                }}
                onDragEnd={() => { this.dragging = undefined; }}>↕</span>
              {([-1, 1] as const).map(direction => {
                const label = direction < 0 ? 'Move up' : 'Move down';
                const neighbor = waiting[index + direction];
                return (
                  <Button key={direction} size="sm" variant="outline-secondary" className="mr-1"
                    aria-label={label + ' render ' + (song?.title || job.sequence)}
                    aria-disabled={busy || !neighbor} title={label}
                    onClick={() => { if (!busy && neighbor) void this.move(job.id, neighbor.id); }}>
                    {direction < 0 ? '↑' : '↓'}
                  </Button>
                );
              })}
            </>
          )}
          #{job.sequence} {song?.title}{' '}
          <small>
            {separatorLabelMap[job.separator as Separator] || job.separator} · {job.kind}
          </small>
        </span>
        <RenderControls job={job} />
      </div>
    );
  };

  render(): JSX.Element | null {
    const { queue, error, busy } = this.state;
    if (!queue) {
      return error ? <Alert variant="warning">{error}</Alert> : null;
    }
    const pending = queue.paused && queue.jobs.some(job => job.status === 'Pausing');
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
        {error && <small role="alert">{error}</small>}
        <small role="status">{this.state.announcement}</small>
        {this.props.songs && (queue.jobs.length > 0 || queue.history.length > 0) && (
          <details className="mt-1">
            <summary>Queue and recent renders</summary>
            {queue.jobs.map(this.row)}
            {queue.history.map(this.row)}
          </details>
        )}
      </section>
    );
  }
}
