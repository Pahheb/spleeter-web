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
  selectBatchFiles, formatSkippedSummary, mergeBatchItems, mergeSkipped,
  runBatchQueue, buildBatchMixPayload, bindBatchRequest, extensionOf,
} = require('./src/components/Upload/batch');

const file = (name, size, lastModified, webkitRelativePath) => ({ name, size, lastModified, webkitRelativePath });
const inputs = [
  { file: file('b.mp3', 10, 2, 'folder/b.mp3'), index: 0 },
  { file: file('notes.txt', 1, 1, 'folder/notes.txt'), index: 1 },
  { file: file('a.wav', 20, 3, 'folder/a.wav'), index: 2 },
  { file: file('cover.JPG', 1, 1, 'folder/cover.JPG'), index: 3 },
  { file: file('more.txt', 1, 1, 'folder/more.txt'), index: 4 },
  { file: file('same.wav', 5, 9, 'folder/a.wav'), index: 6 },
  { file: file('same.wav', 5, 9, 'folder/a.wav'), index: 5 },
];
const selected = selectBatchFiles(inputs);
assert.deepStrictEqual(selected.accepted.map(item => [item.path, item.name, item.order]), [
  ['folder/a.wav', 'a.wav', 2],
  ['folder/a.wav', 'same.wav', 5],
  ['folder/a.wav', 'same.wav', 6],
  ['folder/b.mp3', 'b.mp3', 0],
]);
assert.strictEqual(selected.skipped.total, 3);
assert.deepStrictEqual(selected.skipped.counts, { '.txt': 2, '.jpg': 1 });
assert.strictEqual(formatSkippedSummary(selected.skipped), 'Skipped 3 unsupported files: .jpg (1), .txt (2)');
assert.strictEqual(formatSkippedSummary({ total: 1, counts: { '.ogg': 1 } }), 'Skipped 1 unsupported file: .ogg (1)');
assert.strictEqual(formatSkippedSummary({ total: 0, counts: {} }), '');
assert.strictEqual(extensionOf('.mp3'), '');
assert.deepStrictEqual(mergeSkipped({ total: 1, counts: { '.txt': 1 } }, { total: 2, counts: { '.txt': 1, '.jpg': 1 } }),
  { total: 3, counts: { '.txt': 2, '.jpg': 1 } });

let counter = 0;
const makeKey = () => `key-${++counter}`;
let items = mergeBatchItems([], selected.accepted.slice(0, 4), makeKey);
assert.deepStrictEqual(items.map(item => [item.key, item.path]), [
  ['key-1', 'folder/a.wav'],
  ['key-2', 'folder/a.wav'],
  ['key-3', 'folder/b.mp3'],
]);
items = items.map((item, index) => index === 0 ? { ...item, state: 'success' } : item);
const before = JSON.stringify(items);
const mergedAgain = mergeBatchItems(items, selected.accepted.slice(0, 4), makeKey);
assert.strictEqual(JSON.stringify(mergedAgain), before);
const more = mergeBatchItems(mergedAgain, [
  { file: file('0.wav', 2, 1), path: 'folder/0.wav', name: '0.wav', size: 2, lastModified: 1, order: 0 },
], makeKey);
assert.deepStrictEqual(more.map(item => item.path), ['folder/0.wav', 'folder/a.wav', 'folder/a.wav', 'folder/b.mp3']);
assert.strictEqual(more.find(item => item.path === 'folder/a.wav').key, 'key-1');
assert.strictEqual(more.find(item => item.path === 'folder/a.wav').state, 'success');

const staticPayload = buildBatchMixPayload({
  kind: 'static', model: 'deformer', options: { checkpoint: 's', mode: 4 },
  precision: 'fp32', randomShifts: 0, outputFormat: 0, selected: ['vocals', 'drums'],
});
assert.deepStrictEqual(staticPayload, {
  kind: 'static',
  config: {
    inference_precision: 'fp32',
    separator: 'deformer',
    separator_args: { checkpoint: 's', mode: 4 },
    bitrate: 0,
    parts: ['vocals', 'drums'],
  },
});
const dynamicPayload = buildBatchMixPayload({
  kind: 'dynamic', model: 'stem_fission_dereverb',
  options: { checkpoint: 'm', mode: 12 },
  fission: { quality: 'medium', input: 'isolated' },
  precision: 'bf16', randomShifts: 0, outputFormat: 0, selected: [],
});
assert.deepStrictEqual(dynamicPayload.config.separator_args, { quality: 'medium', input: 'isolated' });
assert.strictEqual(dynamicPayload.config.parts, undefined);
const roformer = buildBatchMixPayload({
  kind: 'dynamic', model: 'bs_roformer', options: { checkpoint: 'm', mode: 12 },
  precision: undefined, randomShifts: 0, outputFormat: 1, selected: [],
});
assert.deepStrictEqual(JSON.parse(JSON.stringify(roformer.config)), {
  separator: 'bs_roformer', separator_args: {}, bitrate: 1,
});

const makeItem = (id, key, state = 'pending') => ({
  id, key, file: {}, path: `${id}.wav`, name: `${id}.wav`, size: 1, lastModified: 1,
  order: 0, state, ...(state === 'error' ? { error: 'old' } : {}),
  ...(state === 'success' ? { result: { mix: 'old' } } : {}),
});
const baseItems = [
  makeItem('a', 'ka'), makeItem('b', 'kb'), makeItem('c', 'kc', 'success'), makeItem('d', 'kd', 'error'),
];
const retrySettings = { separator: 'deformer', separator_args: { checkpoint: 's', mode: 4 } };
const bound = bindBatchRequest(baseItems[1], 'dynamic', retrySettings);
retrySettings.separator_args.mode = 12;
assert.deepStrictEqual(bound.request, {
  kind: 'dynamic', config: { separator: 'deformer', separator_args: { checkpoint: 's', mode: 4 } },
});
const rebound = bindBatchRequest({ ...bound, state: 'error' }, 'static', { parts: ['vocals'] });
assert.deepStrictEqual(rebound.request, bound.request);
const attempts = [];
const states = {};
baseItems.forEach(item => { states[item.id] = { ...item }; });
const update = (id, patch) => {
  Object.assign(states[id], patch);
};
const submit = async item => {
  attempts.push(item.key);
  if (item.key === 'kb' && attempts.filter(key => key === 'kb').length === 1) {
    throw { response: { data: { errors: ['Duplicate mix', 'Try another part'] } } };
  }
  return {
    source_file: 'f', source_track: 't', mix_type: 'static', mix: `mix-${item.id}`,
    render: `render-${item.id}`, status: 'Queued', artist: 'A', title: item.path,
  };
};
(async () => {
  const first = await runBatchQueue(baseItems, submit, update);
  assert.deepStrictEqual(attempts, ['ka', 'kb', 'kd']);
  assert.strictEqual(states.a.state, 'success');
  assert.strictEqual(states.b.state, 'error');
  assert.strictEqual(states.b.error, 'Duplicate mix; Try another part');
  assert.strictEqual(states.d.state, 'success');
  assert.strictEqual(first.find(item => item.id === 'b').state, 'error');
  const second = await runBatchQueue(first, submit, update);
  assert.deepStrictEqual(attempts, ['ka', 'kb', 'kd', 'kb']);
  assert.strictEqual(states.b.state, 'success');
  assert.strictEqual(second.find(item => item.id === 'b').state, 'success');
  assert.strictEqual(second.find(item => item.id === 'c').state, 'success');

  const BatchUpload = require('./src/components/Upload/BatchUpload').default;
  const markup = renderToStaticMarkup(React.createElement(BatchUpload, {
    refresh() {}, onClose() {}, onModeChange() {}, onBusyChange() {},
  }));
  assert.match(markup, /Batch upload files or folder/);
  assert.match(markup, /Choose files/);
  assert.match(markup, /Choose folder/);
  assert.match(markup, /webkitdirectory/);
  assert.match(markup, /batch-dropzone/);
  assert.match(markup, /Static mix/);
  assert.match(markup, /Dynamic mix/);
  const retrying = new BatchUpload({
    refresh() {}, onClose() {}, onModeChange() {}, onBusyChange() {},
  });
  retrying.state = {
    ...retrying.state,
    items: [
      { ...makeItem('success', 'success-key', 'success'), request: bound.request },
      { ...makeItem('retry', 'retry-key', 'error'), request: bound.request },
    ],
  };
  assert.match(renderToStaticMarkup(retrying.render()), /Failed files reuse their original settings/);
  assert.match(renderToStaticMarkup(retrying.render()), /Remove failed file/);
  retrying.setState = patch => {
    retrying.state = typeof patch === 'function' ? patch(retrying.state) : { ...retrying.state, ...patch };
  };
  retrying.removeItem('retry');
  assert.deepStrictEqual(retrying.state.items.map(item => item.id), ['success']);
  console.log('Batch selection, ordering, shared controls, idempotent retry and upload markup checks passed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
