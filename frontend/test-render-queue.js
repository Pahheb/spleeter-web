// Lightweight rendering and command checks using the existing TypeScript and React toolchain.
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
const { default: Queue, describe, RenderControls, sendAction } = require('./src/components/RenderQueue');
const job = { sequence: 3, status: 'Paused', reason: 'manual', total: 4, progress: 25, actions: ['resume', 'cancel'] };
assert.strictEqual(describe(job), 'Paused by you · 25%');
assert.match(describe({ ...job, reason: 'interrupted' }), /interruption/);
const buttons = renderToStaticMarkup(React.createElement(RenderControls, { job }));
assert.match(buttons, /Resume/);
assert.match(buttons, /Cancel/);
assert.doesNotMatch(buttons, /Restart/);
const queue = new Queue({});
queue.state = { queue: { recovered: true, paused: true, jobs: [job], history: [] } };
const recovery = renderToStaticMarkup(queue.render());
assert.match(recovery, /Previous queue recovered/);
assert.match(recovery, /Resume Queue/);
assert.match(recovery, /disabled/);
assert.match(recovery, /Waiting for the render worker/);
const restart = renderToStaticMarkup(React.createElement(RenderControls, {
  job: { ...job, restart_required: true, reason: 'legacy', actions: ['restart', 'cancel'] },
}));
assert.match(restart, /Restart from beginning/);
assert.doesNotMatch(restart, /Resume/);
global.window = { dispatchEvent() {} };
global.fetch = async (path, options) => {
  assert.strictEqual(path, '/api/render-queue/resume/');
  assert.strictEqual(options.method, 'POST');
  assert.deepStrictEqual(JSON.parse(options.body), { generation: 'current' });
  return { ok: false, json: async () => ({ error: 'Queue changed' }) };
};
assert.rejects(sendAction('/api/render-queue/resume/', 'current'), /Queue changed/).then(() => {
  console.log('Render queue controls, recovery and stale activation checks passed');
});

const Fission = require('./src/components/SongTable/Form/FissionForm').default;
const { partsFor } = require('./src/models/PartId');
const { getMixModelPresentation } = require('./src/models/Separator');
const form = (model, quality, track) => renderToStaticMarkup(React.createElement(Fission, {
  model, track, selection: { quality: quality[0] },
  capability: { quality, precisions: ['bf16', 'fp32'], default: 'bf16' },
}));
const small = form('stem_fission_small', ['medium', 'highest']);
assert.match(small, /Highest/);
assert.match(small, /BF16/);
assert.doesNotMatch(small, /Dereverb|>High<|FP16/);
assert.match(form('stem_fission_large', ['medium', 'high', 'highest']), />High</);
const vocal = form('stem_fission_dereverb', ['medium', 'highest'], {
  dynamic: [{ id: 'm', separator: 'deformer', status: 'Done', stem_urls: { vocals: 'v' }, extra_info: [] }],
  static: [{ id: 'n', separator: 'htdemucs', status: 'Done', parts: ['vocals', 'bass'], extra_info: [] }],
});
assert.match(vocal, /isolated vocals/);
assert.match(vocal, /dynamic\/m/);
assert.doesNotMatch(vocal, /static\/n/);
assert.deepStrictEqual(partsFor('stem_fission_dereverb'), ['dry_vocals', 'reverb']);
assert.deepStrictEqual(getMixModelPresentation({separator:'stem_fission_small',extra_info:['256 kbps','Medium']}),
  {label:'Stem Fission Small 4-stem',details:['MP3']});

const { default: Quality, validOverlap } = require('./src/components/SongTable/Form/QualityControls');
const sparse = { overlaps: [.125, .375, .75], default_overlap: .375 };
assert.strictEqual(validOverlap(sparse, .25), .375);
assert.strictEqual(validOverlap(sparse, .125), .125);
const markup = renderToStaticMarkup(React.createElement(Quality, { capability: sparse, overlap: .375 }));
assert.match(markup, /aria-valuetext="37.5%"/);
assert.match(markup, /max="2"/);
assert.match(markup, /step="1"/);
assert.strictEqual(renderToStaticMarkup(React.createElement(Quality, {
  capability: { overlaps: [.5], default_overlap: .5 },
})), '');
const largeCap = { overlaps: [.5, .75], default_overlap: .75, presets: {
  medium: { overlap: .5, refinement_passes: 1 },
  high: { overlap: .5, refinement_passes: 3 },
  highest: { overlap: .75, refinement_passes: 3 },
}};
let picked;
const slider = new Quality({ capability: largeCap, preset: 'medium', change: (o, q) => { picked = [o, q]; } });
const input = slider.render().props.children[0].props.children[1];
input.props.onChange({ target: { value: '1' } });
assert.deepStrictEqual(picked, [.75, 'highest']);
assert.match(renderToStaticMarkup(React.createElement(Quality, {
  capability: largeCap, preset: 'highest',
})), /<option value="1" disabled/);
const Group = require('./src/components/SongTable/Form/SeparatorFormGroup').default;
let changes;
const control = new Group({
  handleModelChange: (...args) => { changes = args; },
  handleRandomShiftsChange: n => { assert.strictEqual(n, 0); },
  handlePrecisionChange: p => { assert.strictEqual(p, undefined); },
});
control.setState = change => Object.assign(control.state, change);
control.state.quality = { htdemucs: { default_overlap: .25 }, deformer: { s: sparse } };
control.changeOptions({ checkpoint: 's', mode: 4, overlap: .5 });
assert.strictEqual(changes[1].overlap, .375);
control.onModelSelectChange('htdemucs');
assert.strictEqual(changes[3], .25);
control.onModelSelectChange('spleeter');
assert.strictEqual(changes[3], undefined);
control.state.fission.stem_fission_dereverb = { default_quality: 'highest' };
control.selectFission('stem_fission_dereverb', { quality: 'medium', input: 'isolated' });
control.resetInference();
assert.deepStrictEqual(changes[2], { quality: 'highest', input: 'isolated' });

queue.props = { songs: [] };
queue.state.queue.jobs = [
  { ...job, id: 'a', sequence: 10 },
  { ...job, id: 'b', sequence: 11 },
  { ...job, id: 'c', sequence: 12, status: 'In Progress' },
];
const controls = renderToStaticMarkup(queue.render());
assert.match(controls, /aria-label="Move up render 10"[^>]+aria-disabled="true"/);
assert.match(controls, /aria-label="Move down render 10"[^>]+aria-disabled="false"/);
assert.doesNotMatch(controls, /Move up render 12/);

async function checkReorder() {
  queue.state.queue.order_revision = 'order-token';
  queue.state.busy = false;
  queue.setState = change => Object.assign(queue.state, change);
  let refreshes = 0;
  queue.load = () => { refreshes++; };
  window.clearTimeout = () => {};
  global.fetch = async (path, options) => {
    assert.strictEqual(path, '/api/render-queue/reorder/');
    assert.deepStrictEqual(JSON.parse(options.body), { ids: ['b', 'a'], order_revision: 'order-token' });
    return { ok: false, json: async () => ({ error: 'Queue changed' }) };
  };
  await queue.move('a', 'b');
  assert.match(queue.state.announcement, /Queue changed/);
  assert.strictEqual(refreshes, 1);
}
checkReorder().catch(error => {
  console.error(error);
  process.exitCode = 1;
});

assert.match(describe({ ...job, elapsed_seconds: 65 }), /1m 5s elapsed/);
assert.match(describe({ ...job, status: 'In Progress', remaining_seconds: 11 }), /About 15s left/);
assert.match(describe({ ...job, status: 'In Progress', remaining_seconds: null }), /ETA unavailable/);

const { selectAudio, sortItems, uploadItems } = require('./src/components/Upload/BatchUpload');
const selection = selectAudio([{ name: '01.WAV' }, { name: 'cover.png' }, { name: '02.flac' }]);
assert.deepStrictEqual(selection.files.map(file => file.name), ['01.WAV', '02.flac']);
assert.strictEqual(selection.skipped, 1);
assert.deepStrictEqual(sortItems([{ path: 'b/02' }, { path: 'a/01' }]).map(row => row.path), ['a/01', 'b/02']);

async function checkBatch() {
  const request = (kind, separator) => ({ kind, options: { separator } });
  const original = request('dynamic', 'spleeter');
  const corrected = request('static', 'deformer');
  const item = (key, extra = {}) => ({ key, file: {}, ...extra });
  const calls = [];
  global.FormData = class {
    fields = {};
    append(key, value) { this.fields[key] = value; }
  };
  global.fetch = async (path, { body }) => {
    assert.strictEqual(path, '/api/render-batch/item/');
    calls.push(body.fields);
    if (body.fields.key === 'second') throw new Error('Connection lost');
    if (body.fields.key === 'third') {
      return { ok: false, status: 400, json: async () => ({ file: ['Invalid file'] }) };
    }
    return { ok: true };
  };
  const results = [];
  await uploadItems([item('first'), item('second'), item('third'), item('fourth')], original, row => results.push(row));
  assert.deepStrictEqual(results.map(row => !!row.done), [true, false, false, true]);
  assert.strictEqual(results[1].retry, original);
  assert.strictEqual(results[2].retry, undefined);
  assert.strictEqual(results[2].error, 'Invalid file');
  calls.length = 0;
  await uploadItems(results, corrected, () => {});
  assert.deepStrictEqual(calls.map(call => [call.key, call.kind]), [['second', 'dynamic'], ['third', 'static']]);
}
async function checkMixer() {
  const Module = require('module');
  const load = Module._load;
  const starts = [];
  let running = 0;
  let maxRunning = 0;
  let disposed = 0;
  const tone = {
    Transport: { stop() {} },
    getContext: () => ({ decodeAudioData: async () => ({ duration: 8 }) }),
    Player: class {
      volume = {};
      toDestination() { return this; }
      sync() { return this; }
      start(position) { starts.push(position); }
      unsync() { return this; }
      dispose() { disposed++; }
    },
  };
  require.extensions['.css'] = () => {};
  Module._load = function (id, ...args) {
    return id === 'tone' ? tone : id === '@jeffreyca/ffmpeg' ? {} : load.call(this, id, ...args);
  };
  let Mixer;
  try {
    Mixer = require('./src/components/Mixer/MixerPlayer').default;
  } finally {
    Module._load = load;
  }
  window.setInterval = () => 1;
  window.clearInterval = () => {};
  global.document = { addEventListener() {}, removeEventListener() {} };
  const parts = partsFor('deformer', 12);
  const urls = Object.fromEntries(parts.map(part => [part, '/media/' + part]));
  const requests = [];
  global.fetch = async url => {
    requests.push(url);
    running++;
    maxRunning = Math.max(maxRunning, running);
    await new Promise(resolve => setImmediate(resolve));
    return { ok: true, arrayBuffer() { running--; return new ArrayBuffer(16); } };
  };
  const mixer = new Mixer({ data: { parts, stem_urls: urls } });
  let loaded;
  const complete = new Promise(resolve => { loaded = resolve; });
  mixer.setState = (change, callback) => {
    Object.assign(mixer.state, typeof change === 'function' ? change(mixer.state) : change);
    if (callback) callback();
    if (!mixer.state.loadingAll) loaded();
  };
  mixer.componentDidMount();
  await complete;
  assert.strictEqual(requests.length, 12);
  assert.strictEqual(new Set(requests).size, 12);
  assert.strictEqual(maxRunning, 1);
  assert.deepStrictEqual(starts, Array(12).fill(0));
  mixer.componentWillUnmount();
  assert.strictEqual(disposed, 12);
}

async function checkFolderSession() {
  const { initializeFolderSession, hasFolderSession, folderRequest } =
    require('./src/components/localFolderSession');
  const storage = new Map();
  const events = {};
  window.location = { protocol: 'https:', hostname: 'example.test', hash: '#local-folders=43210.' + 'x'.repeat(43) };
  window.history = { replaceState() { window.location.hash = ''; } };
  window.sessionStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) };
  window.addEventListener = (name, action) => { events[name] = action; };
  window.setTimeout = () => 1;
  initializeFolderSession();
  assert.strictEqual(hasFolderSession(), false);
  assert.strictEqual(window.location.hash, '');
  assert.strictEqual(storage.size, 0);

  const first = 'a'.repeat(43);
  const second = 'b'.repeat(43);
  window.location = { protocol: 'http:', hostname: '127.0.0.1', hash: '#local-folders=43210.' + first };
  initializeFolderSession();
  assert.strictEqual(hasFolderSession(), true);
  assert.strictEqual(window.location.hash, '');
  let rejectOld;
  global.fetch = (url, request) => {
    assert.strictEqual(url, 'http://127.0.0.1:43210/result');
    assert.strictEqual(request.headers.Authorization, 'Bearer ' + first);
    return new Promise(resolve => { rejectOld = resolve; });
  };
  const stale = folderRequest('static', 'item', 'open');
  window.location.hash = '#local-folders=43211.' + second;
  events.hashchange();
  rejectOld({ ok: false, json: async () => ({ error: 'expired' }) });
  assert.strictEqual(await stale, undefined);
  global.fetch = async (url, request) => {
    assert.strictEqual(url, 'http://127.0.0.1:43211/result');
    assert.strictEqual(request.headers.Authorization, 'Bearer ' + second);
    assert.deepStrictEqual(JSON.parse(request.body), { kind: 'dynamic', id: 'item', action: 'copy' });
    return { ok: true, json: async () => ({ path: '/test/result', opened: null }) };
  };
  assert.deepStrictEqual(await folderRequest('dynamic', 'item', 'copy'), { path: '/test/result', opened: null });
}

// The queue command test installs its own fetch stub first.
setImmediate(async () => {
  try {
    await checkBatch();
    await checkMixer();
    await checkFolderSession();
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  }
});
