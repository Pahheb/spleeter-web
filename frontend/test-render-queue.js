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
const {
  default: Queue, describe, formatTiming, formatDuration, RenderControls,
  sendAction, sendReorder, isReorderable, ReorderConflict,
} = require('./src/components/RenderQueue');
const job = { sequence: 3, status: 'Paused', reason: 'manual', total: 4, progress: 25, actions: ['resume', 'cancel'] };
assert.strictEqual(describe(job), 'Paused by you · 25%');
assert.strictEqual(formatDuration(3725), '1:02:05');
const runningTiming = {
  ...job, status: 'In Progress', actions: ['pause', 'cancel'],
  timing: { elapsed_ms: 65000, eta_seconds: 125.4, eta_state: 'estimated', stage: 'inferring' },
};
assert.strictEqual(formatTiming(runningTiming), 'Elapsed 1:05 · ETA ~2:05');
const runningMarkup = renderToStaticMarkup(React.createElement(RenderControls, { job: runningTiming }));
assert.match(runningMarkup, /Elapsed 1:05 · ETA ~2:05/);
assert.match(renderToStaticMarkup(React.createElement(RenderControls, {
  job: { ...runningTiming, timing: { ...runningTiming.timing, eta_state: 'calculating', eta_seconds: null } },
})), /ETA Calculating…/);
assert.match(formatTiming({
  ...runningTiming,
  timing: { ...runningTiming.timing, eta_state: 'stage_estimated', eta_seconds: 3 },
}), /Current stage ~0:03 \(overall ETA calculating\)/);
assert.match(renderToStaticMarkup(React.createElement(RenderControls, {
  job: { ...runningTiming, timing: { elapsed_ms: 1000, eta_state: 'unavailable', eta_seconds: null, stage: 'loading' } },
})), /ETA Unavailable/);
assert.strictEqual(formatTiming(job), '');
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
const queued = {
  ...job, id: 'q1', sequence: 1, status: 'Queued', source: 's', separator: 'deformer',
  kind: 'dynamic', actions: ['pause', 'cancel'], total: 0, progress: 0,
};
const running = { ...queued, id: 'r1', sequence: 2, status: 'In Progress' };
const reorderQueue = new Queue({ songs: [{ id: 's', title: 'Song' }], refresh() {} });
assert.strictEqual(isReorderable(queued), true);
assert.strictEqual(isReorderable(running), false);
const queuedMarkup = renderToStaticMarkup(reorderQueue.row(queued, [queued, running], 0));
assert.match(queuedMarkup, /Move up/);
assert.match(queuedMarkup, /Move down/);
assert.match(queuedMarkup, /Drag to reorder/);
assert.match(queuedMarkup, /data-reorder-action="handle"/);
const runningRowMarkup = renderToStaticMarkup(reorderQueue.row(running, [queued, running], -1));
assert.doesNotMatch(runningRowMarkup, /Move up|Move down|Drag to reorder/);

(async () => {
  await assert.rejects(sendAction('/api/render-queue/resume/', 'current'), /Queue changed/);
  const first = { ...queued, id: 'a', sequence: 1 };
  const second = { ...queued, id: 'b', sequence: 2 };
  const snapshot = {
    generation: 'g', revision: 8, recovered: false, paused: false, online: true,
    jobs: [second, first], history: [],
  };
  const reorder = new Queue({ songs: [{ id: 's', title: 'Song' }], refresh() {} });
  reorder.state = {
    queue: { ...snapshot, revision: 7, jobs: [first, second] }, busy: false, error: '', announcement: '',
  };
  reorder.setState = (change, callback) => {
    Object.assign(reorder.state, typeof change === 'function' ? change(reorder.state) : change);
    if (callback) callback();
  };
  global.fetch = async (path, options) => {
    assert.strictEqual(path, '/api/render-queue/reorder/');
    assert.strictEqual(options.method, 'POST');
    assert.deepStrictEqual(JSON.parse(options.body), { revision: 7, jobs: ['b', 'a'] });
    return { ok: true, json: async () => snapshot };
  };
  await reorder.reorder('a', 1, 'down');
  assert.deepStrictEqual(reorder.state.queue.jobs.map(item => item.id), ['b', 'a']);
  assert.strictEqual(reorder.state.queue.revision, 8);
  assert.match(reorder.state.announcement, /position 2 of 2/);
  assert.strictEqual(reorder.state.busy, false);
  global.fetch = async () => ({
    ok: false,
    json: async () => ({ error: 'Queue changed. Refresh before reordering.', ...snapshot, revision: 9 }),
  });
  await assert.rejects(sendReorder(7, ['b', 'a']), error => {
    assert.ok(error instanceof ReorderConflict);
    assert.strictEqual(error.snapshot.revision, 9);
    assert.strictEqual(error.message, 'Queue changed. Refresh before reordering.');
    return true;
  });
  console.log('Render queue controls, reorder, recovery and stale activation checks passed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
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
const batchVocal = renderToStaticMarkup(React.createElement(Fission, {
  model: 'stem_fission_dereverb', batch: true, selection: { quality: 'medium' },
  capability: { quality: ['medium', 'highest'], precisions: ['bf16', 'fp32'], default: 'bf16' },
}));
assert.match(batchVocal, /Uploaded files contain only isolated vocals/);
assert.match(batchVocal, /Choose isolated vocals/);
assert.doesNotMatch(batchVocal, /dynamic\//);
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
