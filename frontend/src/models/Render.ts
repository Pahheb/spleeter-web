export type RenderAction = 'pause' | 'resume' | 'cancel' | 'restart';
export interface RenderTiming {
  elapsed_ms: number;
  eta_seconds: number | null;
  eta_state: 'estimated' | 'stage_estimated' | 'calculating' | 'unavailable' | 'complete';
  stage: string;
  progress_fraction?: number | null;
}
export interface RenderJob {
  id: string;
  source: string;
  mix: string;
  kind: 'static' | 'dynamic';
  separator: string;
  sequence: number;
  rank?: number;
  status: 'Queued' | 'In Progress' | 'Pausing' | 'Paused' | 'Completed' | 'Failed' | 'Cancelled';
  reason: string;
  resumable: boolean;
  restart_required: boolean;
  error: string;
  progress: number;
  total: number;
  committed: number;
  actions: RenderAction[];
  timing?: RenderTiming;
}
export interface QueueState {
  generation: string;
  revision: number;
  recovered: boolean;
  paused: boolean;
  online: boolean;
  jobs: RenderJob[];
  history: RenderJob[];
}
