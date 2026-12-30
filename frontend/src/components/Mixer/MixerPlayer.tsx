import { createFFmpeg, FFmpeg } from '@jeffreyca/ffmpeg';
import * as React from 'react';
import { Alert, Button } from 'react-bootstrap';
import * as Tone from 'tone';
import { DynamicMix } from '../../models/DynamicMix';
import { labels, PartId } from '../../models/PartId';
import ExportModal from './ExportModal';
import './MixerPlayer.css';
import PlayerUI from './PlayerUI';
import VolumeUI from './VolumeUI';

interface Props {
  data?: DynamicMix;
}
interface Channel {
  gain: number;
  muted: boolean;
  solo: boolean;
  loading: boolean;
  loaded: boolean;
}
interface State {
  channels: Record<string, Channel>;
  duration: number;
  elapsed: number;
  playing: boolean;
  exportRatio: number;
  exporting: boolean;
  showExport: boolean;
  error?: string;
}

const muteKeys = '1234567890-=';
const soloKeys = 'qwertyuiop[]';

class MixerPlayer extends React.Component<Props, State> {
  private players = new Map<PartId, Tone.Player>();
  private requests = new Map<PartId, AbortController>();
  private exportRequest = new AbortController();
  private ffmpeg?: FFmpeg;
  private disposed = false;
  private interval?: number;
  private seeking = false;
  private parts = this.props.data?.parts.filter(p => this.props.data?.stem_urls[p]) ?? [];
  private native = this.props.data?.parts.length === 12;

  state: State = {
    channels: this.parts.reduce<Record<string, Channel>>((result, p) => {
      result[p] = { gain: 1, muted: false, solo: false, loading: false, loaded: false };
      return result;
    }, {}),
    duration: 0,
    elapsed: 0,
    playing: false,
    exportRatio: 0,
    exporting: false,
    showExport: false,
  };

  componentDidMount(): void {
    document.addEventListener('keydown', this.key);
    this.interval = window.setInterval(() => {
      if (!this.state.playing || this.seeking) {
        return;
      }
      if (Tone.Transport.seconds >= this.state.duration) {
        Tone.Transport.stop();
        this.setState({ playing: false, elapsed: 0 });
      } else {
        this.setState({ elapsed: Tone.Transport.seconds });
      }
    }, 100);
    if (!this.native) {
      void this.loadAll();
    }
  }

  componentWillUnmount(): void {
    this.disposed = true;
    document.removeEventListener('keydown', this.key);
    window.clearInterval(this.interval);
    Tone.Transport.stop();
    this.requests.forEach(request => request.abort());
    this.exportRequest.abort();
    this.players.forEach(player => player.unsync().dispose());
    this.players.clear();
    try {
      this.ffmpeg?.exit();
    } catch {
      /* worker already closed */
    }
  }

  private key = (event: KeyboardEvent): void => {
    if (
      this.state.showExport ||
      event.repeat ||
      (event.key === ' ' && (event.target as HTMLElement)?.matches('button,a')) ||
      (event.target as HTMLElement)?.matches('input,textarea,select,[contenteditable=true]')
    ) {
      return;
    }
    const key = event.key.toLowerCase();
    const mute = this.parts[muteKeys.indexOf(key)];
    const solo = this.parts[soloKeys.indexOf(key)];
    if (mute) {
      this.mute(mute);
    } else if (solo) {
      this.solo(solo, !event.ctrlKey && !event.metaKey && !event.shiftKey);
    } else if (key === ' ' && this.players.size) {
      void this.play();
    } else {
      return;
    }
    event.preventDefault();
  };

  private update = (id: PartId, change: Partial<Channel>): void => {
    if (!this.disposed) {
      this.setState(
        ({ channels }) => ({ channels: { ...channels, [id]: { ...channels[id], ...change } } }),
        this.applyVolumes
      );
    }
  };

  private gain = (id: PartId): number => {
    const channel = this.state.channels[id];
    const soloed = this.parts.some(p => this.state.channels[p].solo);
    return channel.muted || (soloed && !channel.solo) ? 0 : channel.gain;
  };

  private applyVolumes = (): void => {
    this.players.forEach((player, id) => {
      player.volume.value = 20 * Math.log10(this.gain(id));
    });
  };

  private mute = (id: PartId): void => this.update(id, { muted: !this.state.channels[id].muted });
  private solo = (id: PartId, exclusive: boolean): void => {
    this.setState(({ channels }) => {
      const next = { ...channels };
      if (exclusive && !channels[id].solo) {
        this.parts.forEach(p => {
          next[p] = { ...channels[p], solo: false };
        });
      }
      next[id] = { ...channels[id], solo: !channels[id].solo };
      return { channels: next };
    }, this.applyVolumes);
  };

  private load = async (id: PartId): Promise<void> => {
    const url = this.props.data?.stem_urls[id];
    if (!url || this.disposed || this.requests.has(id) || this.players.has(id)) {
      return;
    }
    const controller = new AbortController();
    this.requests.set(id, controller);
    this.update(id, { loading: true });
    try {
      const response = await fetch(url, { signal: controller.signal });
      if (!response.ok) {
        throw Error(response.statusText);
      }
      const buffer = await Tone.getContext().decodeAudioData(await response.arrayBuffer());
      if (controller.signal.aborted || this.disposed) {
        return;
      }
      const player = new Tone.Player(buffer).toDestination();
      player.volume.value = 20 * Math.log10(this.gain(id));
      this.players.set(id, player);
      player.sync().start(0);
      this.update(id, { loaded: true });
      this.setState({ duration: buffer.duration });
    } catch {
      if (!controller.signal.aborted && !this.disposed) {
        this.setState({ error: 'Could not load ' + labels[id] + '. Check your browser memory and audio format.' });
      }
    } finally {
      if (this.requests.get(id) === controller) {
        this.requests.delete(id);
        this.update(id, { loading: false });
      }
    }
  };

  private loadAll = async (): Promise<void> => {
    for (const id of this.parts) {
      if (this.disposed) {
        return;
      }
      await this.load(id);
    }
  };

  private toggleLoad = (id: PartId): void => {
    if (this.state.playing) {
      Tone.Transport.pause();
      this.setState({ playing: false });
    }
    if (!this.players.has(id) && !this.requests.has(id)) {
      void this.load(id);
      return;
    }
    this.requests.get(id)?.abort();
    this.requests.delete(id);
    this.players.get(id)?.unsync().dispose();
    this.players.delete(id);
    this.update(id, { loaded: false, loading: false });
  };

  private play = async (): Promise<void> => {
    if (this.state.playing) {
      Tone.Transport.pause();
      this.setState({ playing: false });
      return;
    }
    if (!this.players.size || this.requests.size) {
      return;
    }
    await Tone.start();
    if (this.disposed) {
      return;
    }
    Tone.Transport.start();
    this.setState({ playing: true });
  };

  private browserMix = async (data: DynamicMix, ext: string): Promise<Blob> => {
    const ffmpeg = createFFmpeg({
      corePath: '/static/dist/node_modules/@jeffreyca/ffmpeg.wasm-core/dist/ffmpeg-core.js',
      progress: ({ ratio }) => {
        if (!this.disposed) {
          this.setState({ exportRatio: ratio });
        }
      },
    });
    this.ffmpeg = ffmpeg;
    const args: string[] = [];
    const filters: string[] = [];
    try {
      await ffmpeg.load();
      for (const [i, p] of this.parts.entries()) {
        const file = p + '.' + ext;
        const response = await fetch(data.stem_urls[p] as string, { signal: this.exportRequest.signal });
        if (!response.ok) {
          throw Error('Could not read stem');
        }
        ffmpeg.FS('writeFile', file, new Uint8Array(await response.arrayBuffer()));
        args.push('-i', file);
        filters.push('[' + i + ':a]volume=' + this.gain(p) + '[a' + i + ']');
      }
      const inputs = this.parts.map((_, i) => '[a' + i + ']').join('');
      filters.push(inputs + 'amix=inputs=' + this.parts.length + ':duration=first:normalize=0[out]');
      args.push('-filter_complex', filters.join(';'), '-map', '[out]');
      if (ext === 'mp3') {
        args.push('-b:a', data.bitrate + 'k');
      } else {
        args.push('-sample_fmt', 's16');
      }
      const output = 'output.' + ext;
      await ffmpeg.run(...args, output);
      return new Blob([ffmpeg.FS('readFile', output)]);
    } finally {
      try {
        ffmpeg.exit();
      } catch {
        /* initialization failed */
      }
      this.ffmpeg = undefined;
    }
  };

  private exportMix = async (name: string): Promise<void> => {
    const data = this.props.data;
    if (!data) {
      return;
    }
    this.setState({ exporting: true, exportRatio: 0, error: undefined });
    try {
      const ext = data.bitrate === 0 ? 'wav' : data.bitrate === 1 ? 'flac' : 'mp3';
      let blob: Blob;
      if (data.separator === 'deformer' || data.separator.startsWith('stem_fission_')) {
        const gains: Record<string, number> = {};
        this.parts.forEach(id => {
          gains[id] = this.gain(id);
        });
        const response = await fetch('/api/mix/dynamic/' + data.id + '/export/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ gains }),
          signal: this.exportRequest.signal,
        });
        if (!response.ok) {
          throw Error('Export failed');
        }
        blob = await response.blob();
      } else {
        blob = await this.browserMix(data, ext);
      }
      if (this.disposed) {
        return;
      }
      const link = document.createElement('a');
      const url = URL.createObjectURL(blob);
      link.href = url;
      link.download = name + '.' + ext;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch {
      if (!this.disposed) {
        this.setState({
          error:
            data.separator === 'deformer' || data.separator.startsWith('stem_fission_')
              ? 'Server export failed. Check the API logs and storage.'
              : 'Export failed. Check cross-origin isolation and HTTPS or localhost.',
        });
      }
    } finally {
      if (!this.disposed) {
        this.setState({ showExport: false, exporting: false });
      }
    }
  };

  render(): JSX.Element {
    const { data } = this.props;
    const { channels, playing, duration, elapsed, showExport, exporting, exportRatio, error } = this.state;
    const loading = this.parts.some(id => channels[id].loading);
    return (
      <div>
        {error && (
          <Alert variant="danger" dismissible onClose={() => this.setState({ error: undefined })}>
            {error}
          </Alert>
        )}
        <PlayerUI
          isExportDisabled={exporting || !this.parts.length}
          isExportInitializing={false}
          isPlayDisabled={!this.players.size || loading}
          isPlaying={playing}
          onExportClick={() => this.setState({ showExport: true })}
          onPlayClick={this.play}
          onBeforeSeek={() => {
            this.seeking = true;
          }}
          onSeeking={seconds => {
            if (typeof seconds === 'number') {
              this.setState({ elapsed: seconds });
            }
          }}
          onAfterSeek={seconds => {
            if (typeof seconds === 'number') {
              Tone.Transport.seconds = seconds;
            }
            this.seeking = false;
          }}
          secondsElapsed={elapsed}
          durationSeconds={duration}
        />
        {this.native && (
          <Alert variant="info" className="mt-3">
            Load the stems you want to hear. Export includes all unmuted stems, including unloaded ones, and respects
            solo.
            <div className="mt-2">
              <Button size="sm" disabled={playing || loading} onClick={this.loadAll}>
                Load all stems
              </Button>
              <span className="ml-2">
                About{' '}
                {duration
                  ? Math.ceil((duration * Tone.getContext().sampleRate * 96) / 1048576) + ' MiB'
                  : '1.2 GiB for five minutes'}{' '}
                of decoded audio.
              </span>
            </div>
          </Alert>
        )}
        {this.parts.map(id => {
          const c = channels[id];
          return (
            <div key={id} className="d-flex align-items-center justify-content-center flex-wrap">
              {(this.native || (!c.loaded && !c.loading)) && (
                <Button size="sm" variant="outline-secondary" className="mr-2" onClick={() => this.toggleLoad(id)}>
                  {c.loading ? 'Cancel' : c.loaded ? 'Unload' : 'Load'}
                </Button>
              )}
              <VolumeUI
                id={id}
                url={data?.stem_urls[id]}
                disabled={false}
                isActive={this.gain(id) > 0}
                isMuted={c.muted}
                isSoloed={c.solo}
                onMuteClick={this.mute}
                onSoloClick={this.solo}
                onVolChange={(key, pct) => this.update(key, { gain: pct / 100 })}
              />
            </div>
          );
        })}
        <div className="text-center mt-4">
          <Button href={'/api/mix/dynamic/' + data?.id + '/stems.zip'} variant="success">
            Download all stems (.zip)
          </Button>
        </div>
        <Alert className="mt-4" variant="info">
          Mute in row order <kbd>{muteKeys.slice(0, this.parts.length).split('').join(' ')}</kbd>
          <br />
          Solo in row order <kbd>{soloKeys.slice(0, this.parts.length).toUpperCase().split('').join(' ')}</kbd>
          <br />
          Hold Ctrl, Cmd or Shift to solo multiple parts. Space toggles playback.
        </Alert>
        <ExportModal
          defaultName={data?.title + ' - ' + data?.artist}
          show={showExport}
          hide={() => this.setState({ showExport: false })}
          submit={this.exportMix}
          isExporting={exporting}
          exportRatio={exportRatio}
        />
      </div>
    );
  }
}
export default MixerPlayer;
