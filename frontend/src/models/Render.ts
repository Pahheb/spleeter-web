export type RenderAction = 'pause' | 'resume' | 'cancel' | 'restart';
export interface RenderJob {
  id: string;
  source: string;
  mix: string;
  kind: 'static' | 'dynamic';
  separator: string;
  sequence: number;
  status: 'Queued' | 'In Progress' | 'Pausing' | 'Paused' | 'Completed' | 'Failed' | 'Cancelled';
  reason: string;
  resumable: boolean;
  restart_required: boolean;
  error: string;
  progress: number;
  total: number;
  committed: number;
  elapsed_seconds: number | null;
  remaining_seconds: number | null;
  actions: RenderAction[];
}
export interface QueueState {
  generation: string;
  order_revision: string;
  recovered: boolean;
  paused: boolean;
  online: boolean;
  jobs: RenderJob[];
  history: RenderJob[];
}
