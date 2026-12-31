import { labels, PartId } from '../../models/PartId';

export interface PlaybackStem {
  id: PartId;
  url: string;
}

export interface PlaybackMedia {
  src: string;
  crossOrigin: string | null;
  preload: string;
  currentTime: number;
  readonly duration: number;
  readonly paused: boolean;
  readonly ended: boolean;
  readonly readyState: number;
  readonly seeking?: boolean;
  playbackRate: number;
  volume: number;
  muted: boolean;
  error?: unknown;
  play(): Promise<void>;
  pause(): void;
  load?(): void;
  addEventListener(type: string, listener: (event: any) => void): void;
  removeEventListener(type: string, listener: (event: any) => void): void;
  removeAttribute?(name: string): void;
}

export interface PlaybackState {
  duration: number;
  elapsed: number;
  playing: boolean;
  buffering: boolean;
  ready: boolean;
  error?: string;
}

export interface PlaybackSessionOptions {
  createMedia: (url: string) => PlaybackMedia;
  setInterval?: (fn: () => void, ms: number) => any;
  clearInterval?: (id: any) => void;
  onState?: (state: PlaybackState) => void;
}

interface Entry {
  id: PartId;
  url: string;
  media: PlaybackMedia;
  listeners: Array<[string, (event: any) => void]>;
  metadata: boolean;
}

/** Keep stem playback aligned to the shared clock without audible correction. */
export const SYNC_TOLERANCE = 0.005;
export const HARD_RESYNC = 0.05;
export const MAX_RATE_NUDGE = 0.02;
export const MONITOR_INTERVAL_MS = 50;

function isPartId(id: string): id is PartId {
  return Object.prototype.hasOwnProperty.call(labels, id);
}

function clamp(value: number, low: number, high: number): number {
  return Math.max(low, Math.min(high, value));
}

export function sessionKey(mix?: {
  id: string;
  parts: PartId[];
  stem_urls: Partial<Record<PartId, string>>;
}): string {
  if (!mix) {
    return '';
  }
  const urls = mix.parts
    .filter(part => mix.stem_urls[part])
    .map(part => `${part}=${mix.stem_urls[part]}`)
    .join('&');
  return `${mix.id}:${urls}`;
}

export function stemsForMix(mix?: {
  parts: PartId[];
  stem_urls: Partial<Record<PartId, string>>;
}): PlaybackStem[] {
  if (!mix) {
    return [];
  }
  const seen = new Set<PartId>();
  const stems: PlaybackStem[] = [];
  mix.parts.forEach(part => {
    const url = mix.stem_urls[part];
    if (url && !seen.has(part)) {
      seen.add(part);
      stems.push({ id: part, url });
    }
  });
  return stems;
}

/**
 * One synchronized, range-backed playback session for every stem of a dynamic mix.
 * Each HTML media element streams from the server with browser-managed bounded
 * buffering, while play, pause, seek, buffering and fine alignment run as a group.
 */
export default class StemPlaybackSession {
  private entries: Entry[] = [];
  private gains: Record<string, number> = {};
  private metadataCount = 0;
  private duration = 0;
  private elapsed = 0;
  private ready = false;
  private desiredPlaying = false;
  private buffering = false;
  private resuming = false;
  private disposed = false;
  private operationRevision = 0;
  private timer: any;
  private error?: string;
  private readonly options: PlaybackSessionOptions;
  private readonly createTimer?: (fn: () => void, ms: number) => any;
  private readonly clearTimer?: (id: any) => void;

  constructor(stems: PlaybackStem[], options: PlaybackSessionOptions) {
    this.options = options;
    this.createTimer =
      options.setInterval || (typeof setInterval !== 'undefined' ? (fn, ms) => setInterval(fn, ms) : undefined);
    this.clearTimer =
      options.clearInterval || (typeof clearInterval !== 'undefined' ? (id: any) => clearInterval(id) : undefined);
    stems.forEach(stem => {
      this.gains[stem.id] = 1;
      const media = options.createMedia(stem.url);
      const entry: Entry = { id: stem.id, url: stem.url, media, listeners: [], metadata: false };
      this.attach(entry, 'loadedmetadata', () => this.onMetadata(entry));
      this.attach(entry, 'canplay', () => this.onCanPlay());
      this.attach(entry, 'waiting', () => this.onWaiting());
      this.attach(entry, 'ended', () => this.onEnded(entry));
      this.attach(entry, 'error', () => this.onError(entry));
      media.preload = 'auto';
      media.crossOrigin = 'anonymous';
      media.volume = 1;
      media.muted = false;
      media.playbackRate = 1;
      media.src = stem.url;
      if (media.load) {
        media.load();
      }
      this.entries.push(entry);
    });
  }

  private attach(entry: Entry, type: string, listener: (event: any) => void): void {
    entry.listeners.push([type, listener]);
    entry.media.addEventListener(type, listener);
  }

  private emit(): void {
    if (this.disposed || !this.options.onState) {
      return;
    }
    this.options.onState(this.getState());
  }

  getState(): PlaybackState {
    return {
      duration: this.duration,
      elapsed: this.elapsed,
      playing: this.desiredPlaying || this.resuming,
      buffering: this.buffering,
      ready: this.ready,
      error: this.error,
    };
  }

  get mediaCount(): number {
    return this.entries.length;
  }

  clearError(): void {
    if (this.error) {
      this.error = undefined;
      this.emit();
    }
  }

  private master(): Entry | undefined {
    return this.entries[0];
  }

  private onMetadata(entry: Entry): void {
    if (this.disposed || entry.metadata) {
      return;
    }
    entry.metadata = true;
    this.metadataCount += 1;
    const duration = Number(entry.media.duration);
    if (Number.isFinite(duration) && duration > 0) {
      this.duration = Math.max(this.duration, duration);
    }
    if (this.metadataCount >= this.entries.length && this.duration > 0) {
      this.ready = true;
      this.emit();
    }
  }

  private onCanPlay(): void {
    if (this.disposed) {
      return;
    }
    if (this.buffering && this.desiredPlaying) {
      this.maybeResume();
    }
  }

  private onWaiting(): void {
    if (this.disposed || !this.desiredPlaying || this.buffering || this.resuming) {
      return;
    }
    this.beginBuffering();
  }

  private onEnded(entry: Entry): void {
    if (this.disposed || !this.desiredPlaying) {
      return;
    }
    if (entry === this.master()) {
      this.finish();
    }
  }

  private onError(entry: Entry): void {
    if (this.disposed) {
      return;
    }
    this.fail(entry, `Could not load ${labels[entry.id]}. Check the audio format and network.`);
  }

  private fail(entry: Entry, message: string): void {
    this.operationRevision++;
    this.error = message;
    this.desiredPlaying = false;
    this.buffering = false;
    this.resuming = false;
    this.stopMonitor();
    this.entries.forEach(item => {
      item.media.pause();
      item.media.muted = false;
      item.media.playbackRate = 1;
    });
    this.emit();
  }

  private allReadyToPlay(): boolean {
    return (
      this.entries.length > 0 &&
      this.entries.every(
        entry => entry.media.readyState >= 3 && entry.media.seeking !== true && !entry.media.error
      )
    );
  }

  private beginBuffering(): void {
    this.operationRevision++;
    const position = this.master()?.media.currentTime;
    if (typeof position === 'number' && Number.isFinite(position)) {
      this.elapsed = position;
    }
    this.buffering = true;
    this.entries.forEach(entry => {
      entry.media.pause();
      entry.media.playbackRate = 1;
    });
    this.stopMonitor();
    this.emit();
  }

  private maybeResume(): void {
    if (this.disposed || !this.desiredPlaying || !this.buffering || this.resuming) {
      return;
    }
    if (!this.allReadyToPlay()) {
      return;
    }
    void this.resumeGroup();
  }

  private async resumeGroup(): Promise<void> {
    if (this.disposed || !this.desiredPlaying || this.resuming) {
      return;
    }
    this.resuming = true;
    const operation = ++this.operationRevision;
    const target = this.duration > 0 ? clamp(this.elapsed, 0, this.duration) : Math.max(0, this.elapsed);
    this.entries.forEach(entry => {
      entry.media.currentTime = target;
      entry.media.muted = true;
      entry.media.playbackRate = 1;
    });
    const started = await this.playAll(operation);
    this.resuming = false;
    if (this.disposed || operation !== this.operationRevision || !this.desiredPlaying || !started) {
      return;
    }
    this.buffering = false;
    this.forceAlign();
    this.entries.forEach(entry => {
      entry.media.muted = false;
    });
    this.startMonitor();
    this.emit();
  }

  private async playAll(operation: number): Promise<boolean> {
    let ok = true;
    const promises = this.entries.map(entry => {
      try {
        const result = entry.media.play();
        if (result && typeof result.catch === 'function') {
          return result.catch(error => {
            if (!this.isAbort(error)) {
              ok = false;
              this.fail(entry, `Could not play ${labels[entry.id]}.`);
            }
          });
        }
      } catch (error) {
        if (!this.isAbort(error)) {
          ok = false;
          this.fail(entry, `Could not play ${labels[entry.id]}.`);
        }
      }
      return Promise.resolve();
    });
    await Promise.all(promises);
    return ok && !this.disposed && operation === this.operationRevision && this.desiredPlaying;
  }

  private isAbort(error: any): boolean {
    return Boolean(error && (error.name === 'AbortError' || error.code === 20));
  }

  async play(): Promise<void> {
    if (this.disposed || !this.ready || this.desiredPlaying) {
      return;
    }
    const operation = ++this.operationRevision;
    this.desiredPlaying = true;
    this.error = undefined;
    const master = this.master();
    if (master && this.duration > 0 && master.media.currentTime >= this.duration - 0.01) {
      this.elapsed = 0;
    }
    const target = this.duration > 0 ? clamp(this.elapsed, 0, this.duration) : Math.max(0, this.elapsed);
    this.emit();
    if (!this.allReadyToPlay()) {
      // Prime loading inside the user gesture, then keep the group paused until
      // every stem can start from the same position. Suppress canplay resumes
      // while priming so the two paths cannot race.
      this.buffering = true;
      this.resuming = true;
      this.emit();
      const primeOperation = operation;
      await Promise.all(
        this.entries.map(entry => {
          entry.media.currentTime = target;
          entry.media.muted = true;
          entry.media.playbackRate = 1;
          let result: Promise<void> | undefined;
          try {
            result = entry.media.play();
          } catch (error) {
            if (!this.isAbort(error)) {
              this.fail(entry, `Could not play ${labels[entry.id]}.`);
            }
          }
          return Promise.resolve(result)
            .catch(error => {
              if (!this.isAbort(error)) {
                this.fail(entry, `Could not play ${labels[entry.id]}.`);
              }
            })
            .then(() => {
              if (primeOperation !== this.operationRevision || this.disposed) {
                return;
              }
              entry.media.pause();
              entry.media.muted = false;
              entry.media.playbackRate = 1;
            });
        })
      );
      this.resuming = false;
      if (this.disposed || operation !== this.operationRevision) {
        return;
      }
      if (this.desiredPlaying && this.allReadyToPlay()) {
        this.maybeResume();
      }
      return;
    }
    this.entries.forEach(entry => {
      entry.media.currentTime = target;
      entry.media.muted = true;
      entry.media.playbackRate = 1;
    });
    this.buffering = true;
    this.resuming = true;
    const started = await this.playAll(operation);
    this.resuming = false;
    if (this.disposed || operation !== this.operationRevision || !this.desiredPlaying || !started) {
      return;
    }
    this.buffering = false;
    this.forceAlign();
    this.entries.forEach(entry => {
      entry.media.muted = false;
    });
    this.startMonitor();
    this.emit();
  }

  pause(): void {
    if (this.disposed) {
      return;
    }
    this.operationRevision++;
    this.desiredPlaying = false;
    this.buffering = false;
    this.resuming = false;
    this.stopMonitor();
    const master = this.master();
    if (master && Number.isFinite(master.media.currentTime)) {
      this.elapsed = master.media.currentTime;
    }
    this.entries.forEach(entry => {
      entry.media.pause();
      entry.media.muted = false;
      entry.media.playbackRate = 1;
    });
    this.emit();
  }

  seek(seconds: number): void {
    if (this.disposed) {
      return;
    }
    const operation = ++this.operationRevision;
    const target = this.duration > 0 ? clamp(seconds, 0, this.duration) : Math.max(0, seconds);
    this.elapsed = target;
    const wasPlaying = this.desiredPlaying;
    if (this.duration > 0 && target >= this.duration - 0.01) {
      this.desiredPlaying = false;
      this.buffering = false;
      this.resuming = false;
      this.stopMonitor();
      this.entries.forEach(entry => {
        entry.media.pause();
        entry.media.currentTime = target;
        entry.media.muted = false;
        entry.media.playbackRate = 1;
      });
      this.emit();
      return;
    }
    this.entries.forEach(entry => {
      entry.media.pause();
      entry.media.currentTime = target;
      entry.media.muted = false;
      entry.media.playbackRate = 1;
    });
    if (wasPlaying) {
      this.buffering = true;
      this.resuming = false;
      this.stopMonitor();
      this.emit();
      this.maybeResume();
    } else {
      this.emit();
    }
  }

  setGain(id: PartId, gain: number): void {
    const value = clamp(Number.isFinite(gain) ? gain : 0, 0, 1);
    this.gains[id] = value;
    const entry = this.entries.find(item => item.id === id);
    if (entry) {
      entry.media.volume = value;
    }
  }

  setGains(gains: Partial<Record<PartId, number>>): void {
    Object.keys(gains).forEach(key => {
      if (isPartId(key)) {
        const gain = gains[key];
        if (gain !== undefined) {
          this.setGain(key, gain);
        }
      }
    });
  }

  getGain(id: PartId): number {
    return this.gains[id] ?? 1;
  }

  /** Align every stem to the shared session clock, correcting small drift smoothly. */
  syncNow(force = false): void {
    if (this.disposed || !this.desiredPlaying || this.buffering || this.resuming) {
      return;
    }
    const master = this.master();
    if (!master) {
      return;
    }
    const reference = master.media.currentTime;
    if (!Number.isFinite(reference)) {
      return;
    }
    this.elapsed = reference;
    this.entries.forEach(entry => {
      if (entry === master) {
        if (entry.media.playbackRate !== 1) {
          entry.media.playbackRate = 1;
        }
        return;
      }
      const drift = entry.media.currentTime - reference;
      const magnitude = Math.abs(drift);
      if (magnitude > HARD_RESYNC || (force && magnitude > SYNC_TOLERANCE)) {
        entry.media.currentTime = reference;
        entry.media.playbackRate = 1;
      } else if (magnitude > SYNC_TOLERANCE) {
        const rate = 1 - drift * 3;
        entry.media.playbackRate = clamp(rate, 1 - MAX_RATE_NUDGE, 1 + MAX_RATE_NUDGE);
      } else if (entry.media.playbackRate !== 1) {
        entry.media.playbackRate = 1;
      }
    });
  }

  private forceAlign(): void {
    this.syncNow(true);
  }

  private startMonitor(): void {
    if (this.timer !== undefined || !this.createTimer) {
      return;
    }
    this.timer = this.createTimer(() => this.tick(), MONITOR_INTERVAL_MS);
  }

  private stopMonitor(): void {
    if (this.timer !== undefined && this.clearTimer) {
      this.clearTimer(this.timer);
      this.timer = undefined;
    }
  }

  /** Drive one monitoring step. Exposed for deterministic alignment tests. */
  tick(): void {
    if (this.disposed || !this.desiredPlaying || this.buffering || this.resuming) {
      return;
    }
    const master = this.master();
    if (!master) {
      return;
    }
    if (master.media.ended) {
      this.finish();
      return;
    }
    this.syncNow();
    this.emit();
  }

  private finish(): void {
    this.operationRevision++;
    this.desiredPlaying = false;
    this.buffering = false;
    this.resuming = false;
    this.stopMonitor();
    this.elapsed = 0;
    this.entries.forEach(entry => {
      entry.media.pause();
      entry.media.currentTime = 0;
      entry.media.playbackRate = 1;
    });
    this.emit();
  }

  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.operationRevision++;
    this.disposed = true;
    this.desiredPlaying = false;
    this.buffering = false;
    this.resuming = false;
    this.stopMonitor();
    this.entries.forEach(entry => {
      entry.media.pause();
      entry.media.playbackRate = 1;
      entry.listeners.forEach(([type, listener]) => {
        entry.media.removeEventListener(type, listener);
      });
      entry.listeners = [];
      entry.media.removeAttribute?.('src');
      entry.media.src = '';
      if (entry.media.load) {
        entry.media.load();
      }
    });
    this.entries = [];
    this.ready = false;
  }
}
