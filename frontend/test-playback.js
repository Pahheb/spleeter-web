const assert = require('assert');
const fs = require('fs');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
require.extensions['.tsx'] = (module, filename) => {
  const { outputText } = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { jsx: ts.JsxEmit.React, target: ts.ScriptTarget.ES2017, module: ts.ModuleKind.CommonJS },
  });
  module._compile(outputText, filename);
};
require.extensions['.ts'] = require.extensions['.tsx'];
require.extensions['.css'] = () => {};
const Session = require('./src/components/Mixer/playback').default;
const {
  sessionKey, stemsForMix, SYNC_TOLERANCE, HARD_RESYNC,
} = require('./src/components/Mixer/playback');
const { nativeParts } = require('./src/models/PartId');
const MixerPlayer = require('./src/components/Mixer/MixerPlayer').default;

const SAMPLE_RATE = 48000;

class FakeMedia {
  constructor(url, options = {}) {
    this._src = '';
    this.crossOrigin = null;
    this.preload = '';
    this._currentTime = 0;
    this.duration = options.duration ?? 300;
    this.paused = true;
    this.ended = false;
    this.readyState = options.readyState ?? 0;
    this.seeking = false;
    this.playbackRate = 1;
    this.volume = 1;
    this.muted = false;
    this.error = undefined;
    this.driftFactor = options.driftFactor ?? 0;
    this.stallOnSeek = options.stallOnSeek ?? false;
    this.listeners = new Map();
    this.playCalls = 0;
    this.pauseCalls = 0;
    this.loadCount = 0;
    this.seekCount = 0;
    this.removedAttributes = [];
  }
  get src() {
    return this._src;
  }
  set src(value) {
    this._src = value;
  }
  get currentTime() {
    return this._currentTime;
  }
  set currentTime(value) {
    const target = Number(value);
    if (!Number.isFinite(target)) {
      return;
    }
    const previous = this._currentTime;
    this._currentTime = target;
    this.seekCount += 1;
    if (this.stallOnSeek && Math.abs(target - previous) > 1) {
      this.readyState = 2;
      this.seeking = true;
    }
  }
  addEventListener(type, listener) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, []);
    }
    this.listeners.get(type).push(listener);
  }
  removeEventListener(type, listener) {
    const list = this.listeners.get(type) || [];
    this.listeners.set(type, list.filter(item => item !== listener));
  }
  listenerCount() {
    let count = 0;
    this.listeners.forEach(list => { count += list.length; });
    return count;
  }
  emit(type, event = {}) {
    [...(this.listeners.get(type) || [])].forEach(listener => listener(event));
  }
  load() {
    this.loadCount += 1;
    this.ended = false;
  }
  play() {
    this.playCalls += 1;
    this.paused = false;
    this.ended = false;
    return Promise.resolve();
  }
  pause() {
    this.pauseCalls += 1;
    this.paused = true;
  }
  removeAttribute(name) {
    this.removedAttributes.push(name);
    if (name === 'src') {
      this._src = '';
    }
  }
  advance(seconds) {
    if (this.paused || this.ended || !this._src) {
      return;
    }
    const next = this._currentTime + seconds * this.playbackRate * (1 + this.driftFactor);
    if (next >= this.duration) {
      this._currentTime = this.duration;
      this.ended = true;
      this.paused = true;
      this.emit('ended');
    } else {
      this._currentTime = next;
    }
  }
}

const driftFactors = [0, 0.002, -0.0015, 0.001, -0.002, 0.0025, -0.0025, 0.0015, -0.0005, 0.0007, -0.0018, 0.0022];

function buildSession(count, options = {}) {
  const stems = nativeParts.slice(0, count).map((id, index) => ({ id, url: `/media/separate/stem-${index}.wav` }));
  const mediaList = [];
  const observed = [];
  const session = new Session(stems, {
    createMedia: url => {
      const index = mediaList.length;
      const media = new FakeMedia(url, {
        duration: options.duration ?? 300,
        readyState: options.readyState ?? 0,
        driftFactor: options.drifts ? options.drifts[index] : 0,
        stallOnSeek: options.stallOnSeek === undefined ? false : options.stallOnSeek === index,
      });
      mediaList.push(media);
      return media;
    },
    setInterval: () => 1,
    clearInterval: () => {},
    onState: state => observed.push(state),
  });
  return { session, mediaList, observed };
}

function markReady(mediaList) {
  mediaList.forEach(media => {
    media.readyState = 4;
    media.seeking = false;
    media.emit('loadedmetadata');
    media.emit('canplay');
  });
}

async function flush(times = 8) {
  for (let i = 0; i < times; i += 1) {
    await Promise.resolve();
  }
}

function spread(mediaList) {
  const reference = mediaList[0].currentTime;
  return mediaList.reduce((max, media) => Math.max(max, Math.abs(media.currentTime - reference)), 0);
}

function runPlayback(session, mediaList, seconds, options = {}) {
  const { tick = 0.05, step = 0.005, impulse = null } = options;
  let elapsed = 0;
  let nextTick = tick;
  let maxSpread = 0;
  const crossings = new Map();
  const pausedTime = [];
  while (elapsed < seconds - 1e-9) {
    const dt = Math.min(step, seconds - elapsed);
    mediaList.forEach((media, index) => {
      const before = media.currentTime;
      media.advance(dt);
      if (impulse !== null && before < impulse && media.currentTime >= impulse) {
        const fraction = (impulse - before) / (media.currentTime - before);
        crossings.set(index, elapsed + fraction * dt);
      }
    });
    elapsed += dt;
    if (mediaList.every(media => media.paused)) {
      pausedTime.push(dt);
    }
    maxSpread = Math.max(maxSpread, spread(mediaList));
    if (elapsed + 1e-9 >= nextTick) {
      session.tick();
      nextTick += tick;
    }
  }
  let impulseSpread = 0;
  if (crossings.size === mediaList.length) {
    const times = [...crossings.values()];
    impulseSpread = Math.max(...times) - Math.min(...times);
  }
  return { maxSpread, impulseSpread, crossings, elapsed, pausedSeconds: pausedTime.reduce((a, b) => a + b, 0) };
}

function baselineToneImpulseSpread(drifts, impulse) {
  // Existing Tone.js path starts every decoded player together once and never
  // corrects relative clock drift while playback continues.
  const times = drifts.map(drift => impulse / (1 + drift));
  return Math.max(...times) - Math.min(...times);
}

(async () => {
  assert.strictEqual(SYNC_TOLERANCE, 0.005);
  assert.ok(HARD_RESYNC > SYNC_TOLERANCE);
  const mix = {
    id: 'mix-a', parts: ['vocals', 'drums', 'bass', 'other'],
    stem_urls: { vocals: '/v', drums: '/d', bass: '/b', other: '/o' },
  };
  assert.deepStrictEqual(stemsForMix(mix), [
    { id: 'vocals', url: '/v' }, { id: 'drums', url: '/d' },
    { id: 'bass', url: '/b' }, { id: 'other', url: '/o' },
  ]);
  assert.deepStrictEqual(stemsForMix({ id: 'x', parts: ['vocals', 'vocals', 'drums'], stem_urls: { vocals: '/v' } }), [
    { id: 'vocals', url: '/v' },
  ]);
  assert.notStrictEqual(sessionKey(mix), sessionKey({ ...mix, stem_urls: { ...mix.stem_urls, vocals: '/v2' } }));
  assert.strictEqual(sessionKey(mix), sessionKey({ ...mix }));
  assert.strictEqual(sessionKey(undefined), '');
  assert.deepStrictEqual(stemsForMix(undefined), []);

  // Long 12-stem fixture: one shared session keeps every stem aligned while the
  // independent Tone.js baseline drifts apart.
  const twelve = buildSession(12, { drifts: driftFactors, duration: 300 });
  assert.strictEqual(twelve.session.mediaCount, 12);
  markReady(twelve.mediaList);
  assert.ok(twelve.mediaList.every(media => media.crossOrigin === 'anonymous'));
  await flush();
  assert.strictEqual(twelve.session.getState().ready, true);
  assert.strictEqual(twelve.session.getState().duration, 300);
  await twelve.session.play();
  assert.strictEqual(twelve.session.getState().playing, true);
  assert.strictEqual(twelve.session.getState().buffering, false);
  const longRun = runPlayback(twelve.session, twelve.mediaList, 75, { impulse: 60 });
  assert.strictEqual(longRun.crossings.size, 12);
  const baselineSpread = baselineToneImpulseSpread(driftFactors, 60);
  assert.ok(longRun.impulseSpread < 0.012,
    `12-stem impulse spread ${(longRun.impulseSpread * 1000).toFixed(2)}ms exceeds bound`);
  assert.ok(longRun.maxSpread < 0.012,
    `12-stem position spread ${(longRun.maxSpread * 1000).toFixed(2)}ms exceeds bound`);
  assert.ok(baselineSpread > longRun.impulseSpread * 10,
    `expected session alignment ${(longRun.impulseSpread * 1000).toFixed(2)}ms to beat Tone drift ${(baselineSpread * 1000).toFixed(2)}ms`);
  const impulseSamples = Math.round(longRun.impulseSpread * SAMPLE_RATE);
  assert.ok(impulseSamples <= Math.ceil(0.012 * SAMPLE_RATE));

  // Seek while playing with a buffering interruption, then a mid-playback stall.
  const stalled = buildSession(12, { drifts: driftFactors, duration: 300, stallOnSeek: 5 });
  markReady(stalled.mediaList);
  await flush();
  await stalled.session.play();
  runPlayback(stalled.session, stalled.mediaList, 3);
  stalled.session.seek(120);
  assert.strictEqual(stalled.session.getState().buffering, true);
  assert.strictEqual(stalled.session.getState().playing, true);
  stalled.mediaList.forEach(media => assert.ok(Math.abs(media.currentTime - 120) < 1e-9));
  assert.ok(stalled.mediaList.every(media => media.paused));
  // The stalled stem recovering lets the whole group resume at the seek target.
  stalled.mediaList[5].readyState = 4;
  stalled.mediaList[5].seeking = false;
  stalled.mediaList[5].emit('canplay');
  await flush();
  assert.strictEqual(stalled.session.getState().buffering, false);
  assert.strictEqual(stalled.session.getState().playing, true);
  const afterSeek = runPlayback(stalled.session, stalled.mediaList, 2.2);
  assert.ok(afterSeek.maxSpread < 0.012);

  // Mid-playback wait event pauses the whole group and resumes from the same point.
  const beforeStall = stalled.mediaList[7].currentTime;
  stalled.mediaList[7].readyState = 2;
  stalled.mediaList[7].emit('waiting');
  assert.strictEqual(stalled.session.getState().buffering, true);
  assert.ok(stalled.mediaList.every(media => media.paused));
  const frozen = runPlayback(stalled.session, stalled.mediaList, 0.8);
  assert.ok(frozen.pausedSeconds > 0.79);
  assert.ok(Math.abs(stalled.mediaList[7].currentTime - beforeStall) < 1e-9);
  stalled.mediaList[7].readyState = 4;
  stalled.mediaList[7].emit('canplay');
  await flush();
  assert.strictEqual(stalled.session.getState().buffering, false);
  assert.strictEqual(stalled.session.getState().playing, true);
  const afterStall = runPlayback(stalled.session, stalled.mediaList, 8, { impulse: beforeStall + 5 });
  assert.strictEqual(afterStall.crossings.size, 12);
  assert.ok(afterStall.impulseSpread < 0.012,
    `post-buffering impulse spread ${(afterStall.impulseSpread * 1000).toFixed(2)}ms exceeds bound`);
  assert.ok(afterStall.maxSpread < 0.012);

  // Pause and seek while paused, then resume and naturally finish.
  stalled.mediaList[5].stallOnSeek = false;
  stalled.session.pause();
  assert.strictEqual(stalled.session.getState().playing, false);
  const pausedAt = stalled.session.getState().elapsed;
  stalled.session.seek(220);
  assert.ok(Math.abs(stalled.session.getState().elapsed - 220) < 1e-9);
  assert.ok(stalled.mediaList.every(media => Math.abs(media.currentTime - 220) < 1e-9));
  assert.ok(stalled.mediaList.every(media => media.paused));
  await stalled.session.play();
  assert.strictEqual(stalled.session.getState().playing, true);
  const resumed = runPlayback(stalled.session, stalled.mediaList, 1);
  assert.ok(resumed.maxSpread < 0.012);
  assert.ok(stalled.session.getState().elapsed > pausedAt + 0.9);
  stalled.session.seek(299.8);
  await flush();
  assert.strictEqual(stalled.session.getState().playing, true);
  runPlayback(stalled.session, stalled.mediaList, 0.5);
  assert.strictEqual(stalled.session.getState().playing, false);
  assert.strictEqual(stalled.session.getState().elapsed, 0);
  assert.ok(stalled.mediaList.every(media => media.currentTime === 0));

  // A fast play promise must not make one stem audible while another is still
  // resolving. Muted playback is aligned before the group becomes audible.
  const delayed = buildSession(2, { readyState: 4, duration: 30 });
  markReady(delayed.mediaList);
  let releaseSlowPlay;
  const slowPlay = new Promise(resolve => { releaseSlowPlay = resolve; });
  const slowMedia = delayed.mediaList[1];
  const normalPlay = slowMedia.play.bind(slowMedia);
  let holdFirstPlay = true;
  slowMedia.play = () => {
    if (holdFirstPlay) {
      holdFirstPlay = false;
      slowMedia.playCalls += 1;
      slowMedia.paused = false;
      return slowPlay;
    }
    return normalPlay();
  };
  const delayedStart = delayed.session.play();
  await flush();
  assert.strictEqual(delayed.session.getState().buffering, true);
  assert.ok(delayed.mediaList.every(media => media.muted));
  assert.ok(delayed.mediaList.every(media => !media.paused));
  delayed.mediaList[0].currentTime = 2;
  releaseSlowPlay();
  await delayedStart;
  assert.strictEqual(delayed.session.getState().buffering, false);
  assert.ok(delayed.mediaList.every(media => !media.muted));
  assert.ok(spread(delayed.mediaList) < 1e-9);
  delayed.session.dispose();

  // A seek supersedes a pending start. A stale play promise may not unmute
  // the fast stem while the replacement seek operation is still waiting.
  const overlapping = buildSession(2, { readyState: 4, duration: 30 });
  markReady(overlapping.mediaList);
  let releaseOld;
  let releaseReplacement;
  const oldPlay = new Promise(resolve => { releaseOld = resolve; });
  const replacementPlay = new Promise(resolve => { releaseReplacement = resolve; });
  const overlapSlowMedia = overlapping.mediaList[1];
  const normalOverlapPlay = overlapSlowMedia.play.bind(overlapSlowMedia);
  let playNumber = 0;
  overlapSlowMedia.play = () => {
    playNumber += 1;
    overlapSlowMedia.playCalls += 1;
    overlapSlowMedia.paused = false;
    if (playNumber === 1) {
      return oldPlay;
    }
    if (playNumber === 2) {
      return replacementPlay;
    }
    return normalOverlapPlay();
  };
  void overlapping.session.play();
  await flush();
  overlapping.session.seek(10);
  await flush();
  releaseOld();
  await flush();
  assert.ok(overlapping.mediaList.every(media => media.muted));
  releaseReplacement();
  await flush();
  assert.ok(overlapping.mediaList.every(media => !media.muted));
  assert.strictEqual(overlapping.session.getState().elapsed, 10);
  overlapping.session.dispose();

  // Seeking exactly to the end stops instead of invoking media.play() there;
  // an explicit subsequent Play restarts from the beginning.
  const endSeek = buildSession(2, { readyState: 4, duration: 30 });
  markReady(endSeek.mediaList);
  await endSeek.session.play();
  endSeek.session.seek(30);
  assert.strictEqual(endSeek.session.getState().playing, false);
  assert.strictEqual(endSeek.session.getState().elapsed, 30);
  assert.ok(endSeek.mediaList.every(media => media.paused));
  await endSeek.session.play();
  assert.strictEqual(endSeek.session.getState().playing, true);
  assert.ok(endSeek.mediaList.every(media => media.currentTime === 0));
  endSeek.session.dispose();

  // Priming when not all stems are ready waits for the slowest canplay event.
  const slow = buildSession(4, { drifts: driftFactors.slice(0, 4) });
  slow.mediaList.forEach((media, index) => {
    media.readyState = index === 0 ? 2 : 4;
    media.emit('loadedmetadata');
  });
  const playPromise = slow.session.play();
  await playPromise;
  assert.strictEqual(slow.session.getState().ready, true);
  assert.strictEqual(slow.session.getState().playing, true);
  assert.strictEqual(slow.session.getState().buffering, true);
  slow.mediaList[0].readyState = 4;
  slow.mediaList[0].emit('canplay');
  await flush();
  assert.strictEqual(slow.session.getState().buffering, false);
  assert.strictEqual(slow.session.getState().playing, true);
  const slowRun = runPlayback(slow.session, slow.mediaList, 3, { impulse: 2 });
  assert.ok(slowRun.impulseSpread < 0.012);

  // Error and garbage collection/disposal paths.
  const broken = buildSession(2);
  markReady(broken.mediaList);
  await flush();
  await broken.session.play();
  broken.mediaList[1].error = { code: 4 };
  broken.mediaList[1].emit('error');
  const brokenState = broken.session.getState();
  assert.match(brokenState.error, /Bass/);
  assert.strictEqual(brokenState.playing, false);
  assert.ok(broken.mediaList.every(media => media.paused));
  broken.session.clearError();
  assert.strictEqual(broken.session.getState().error, undefined);
  broken.session.dispose();
  assert.strictEqual(broken.session.mediaCount, 0);
  broken.mediaList.forEach(media => {
    assert.strictEqual(media.listenerCount(), 0);
    assert.strictEqual(media.src, '');
    assert.strictEqual(media.paused, true);
    assert.ok(media.removedAttributes.includes('src'));
    assert.ok(media.loadCount >= 2);
  });

  // Mixer UI no longer exposes manual Load all / per-stem Load toggles.
  const playerMix = {
    id: 'mix-ui', parts: ['vocals', 'drums'], stem_urls: { vocals: '/v', drums: '/d' },
    separator: 'spleeter', bitrate: 2, extra_info: [], artist: 'A', title: 'T', status: 'Done',
  };
  const markup = renderToStaticMarkup(React.createElement(MixerPlayer, { data: playerMix }));
  assert.match(markup, /Download all stems/);
  assert.doesNotMatch(markup, /Load all stems/);
  assert.doesNotMatch(markup, />Load</);
  assert.doesNotMatch(markup, />Unload</);
  assert.match(markup, /Download Vocals/);
  assert.match(markup, /Download Drums/);

  // Mixer disposes old media/listeners on mix change and unmount while preserving
  // mute/solo gain state application.
  const originalDocument = global.document;
  const created = [];
  const docListeners = new Map();
  global.document = {
    addEventListener(type, listener) {
      docListeners.set(type, listener);
    },
    removeEventListener(type) {
      docListeners.delete(type);
    },
    createElement() {
      const media = new FakeMedia('');
      created.push(media);
      return media;
    },
  };
  try {
    const player = new MixerPlayer({ data: playerMix });
    player.setState = (update, callback) => {
      const patch = typeof update === 'function' ? update(player.state) : update;
      player.state = { ...player.state, ...patch };
      if (callback) {
        callback();
      }
    };
    player.componentDidMount();
    assert.ok(docListeners.has('keydown'));
    assert.ok(player.session);
    assert.strictEqual(player.session.mediaCount, 2);
    assert.strictEqual(created.length, 2);
    assert.strictEqual(created[0].src, '/v');
    const firstMedia = created.slice();
    player.togglePlay();
    player.mute('vocals');
    assert.strictEqual(firstMedia[0].volume, 0);
    assert.strictEqual(firstMedia[1].volume, 1);
    player.solo('drums', true);
    assert.strictEqual(firstMedia[0].volume, 0);
    assert.strictEqual(firstMedia[1].volume, 1);

    const nextMix = {
      ...playerMix, id: 'mix-2', parts: ['bass', 'other'],
      stem_urls: { bass: '/b2', other: '/o2' },
    };
    player.props = { data: nextMix };
    player.componentDidUpdate({ data: playerMix });
    firstMedia.forEach(media => {
      assert.strictEqual(media.listenerCount(), 0);
      assert.strictEqual(media.src, '');
    });
    assert.strictEqual(created.length, 4);
    assert.strictEqual(player.session.mediaCount, 2);
    assert.strictEqual(created[2].src, '/b2');
    assert.strictEqual(created[3].src, '/o2');
    const secondMedia = created.slice(2);
    player.componentWillUnmount();
    assert.strictEqual(docListeners.size, 0);
    secondMedia.forEach(media => {
      assert.strictEqual(media.listenerCount(), 0);
      assert.strictEqual(media.src, '');
    });
  } finally {
    global.document = originalDocument;
  }

  console.log('Synchronized stem playback, seek/buffering, 12-stem alignment, disposal and UI checks passed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
