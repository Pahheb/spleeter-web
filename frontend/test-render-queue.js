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
