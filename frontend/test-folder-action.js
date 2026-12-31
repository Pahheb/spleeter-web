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
  normalizeFolderConfig, normalizeFolderInfo, loadFolderTarget, pairFolderHelper, launchFolder, resolveFolderPath,
  copyFolderPath, rememberFolderSession, forgetFolderSession, folderSessionToken, FolderActionView,
} = require('./src/components/FolderAction');
const FolderAction = require('./src/components/FolderAction').default;

(async () => {
  assert.deepStrictEqual(normalizeFolderConfig({ available: true, helper_url: 'http://127.0.0.1:18765' }), {
    available: true, helper_url: 'http://127.0.0.1:18765',
  });
  assert.strictEqual(normalizeFolderConfig({ available: false }), null);
  assert.strictEqual(normalizeFolderConfig({ available: true, helper_url: '' }), null);
  assert.strictEqual(normalizeFolderConfig(null), null);
  forgetFolderSession('http://127.0.0.1:18765');
  rememberFolderSession('http://127.0.0.1:18765/', 'shared-session');
  assert.strictEqual(folderSessionToken('http://127.0.0.1:18765'), 'shared-session');
  forgetFolderSession('http://127.0.0.1:18765');
  assert.strictEqual(folderSessionToken('http://127.0.0.1:18765'), undefined);
  assert.deepStrictEqual(normalizeFolderInfo({
    available: true, folder: 'id', relative_path: 'separate/id', path: '/host/private/path',
  }), {
    available: true, folder: 'id', relative_path: 'separate/id', error: undefined,
  });
  assert.strictEqual(normalizeFolderInfo({ available: false, relative_path: 'separate/id' }), null);
  assert.strictEqual(normalizeFolderInfo({ available: true, folder: 'id', relative_path: '/host/path' }), null);
  assert.strictEqual(normalizeFolderInfo({ available: true, folder: 'id', relative_path: 'separate/../secret' }), null);
  assert.strictEqual(normalizeFolderInfo({ available: true }), null);

  const hits = [];
  const target = await loadFolderTarget('static', 'mix-id', async url => {
    hits.push(url);
    if (url === '/api/local-folder/') {
      return { status: 200, data: { available: true, helper_url: 'http://127.0.0.1:18765' } };
    }
    return { status: 200, data: { available: true, relative_path: 'separate/mix-id', folder: 'mix-id' } };
  });
  assert.deepStrictEqual(hits, ['/api/local-folder/', '/api/local-folder/static/mix-id/']);
  assert.deepStrictEqual(target, {
    kind: 'static', id: 'mix-id', helperUrl: 'http://127.0.0.1:18765',
    relativePath: 'separate/mix-id',
  });
  assert.strictEqual(await loadFolderTarget('dynamic', 'id', async () => ({
    status: 200, data: { available: false },
  })), null);
  let infoHits = 0;
  assert.strictEqual(await loadFolderTarget('dynamic', 'id', async url => {
    if (url === '/api/local-folder/') {
      return { status: 200, data: { available: true, helper_url: 'http://127.0.0.1:18765' } };
    }
    infoHits += 1;
    return { status: 409, data: { available: false, error: 'not published' } };
  }), null);
  assert.strictEqual(infoHits, 1);
  assert.strictEqual(await loadFolderTarget('dynamic', 'id', async url => {
    if (url === '/api/local-folder/') {
      return { status: 200, data: { available: true, helper_url: 'http://127.0.0.1:18765' } };
    }
    return { status: 200, data: { available: true, folder: 'id', relative_path: '../outside' } };
  }), null);
  assert.strictEqual(await loadFolderTarget('dynamic', 'id', async () => { throw new Error('offline'); }), null);

  let request;
  const fetcher = async (url, options) => {
    request = { url, options };
    return { ok: true, status: 200, json: async () => ({ opened: true }) };
  };
  assert.deepStrictEqual(
    await launchFolder('http://127.0.0.1:18765/', 'session-token', 'dynamic', 'mix-id', fetcher),
    { ok: true }
  );
  assert.strictEqual(request.url, 'http://127.0.0.1:18765/open');
  assert.strictEqual(request.options.method, 'POST');
  assert.strictEqual(request.options.headers.Authorization, 'Bearer session-token');
  assert.strictEqual(request.options.headers['Content-Type'], 'application/json');
  assert.deepStrictEqual(JSON.parse(request.options.body), { kind: 'dynamic', id: 'mix-id' });

  const paired = await pairFolderHelper('http://127.0.0.1:18765', 'one-time-code', async (url, options) => {
    request = { url, options };
    return { ok: true, status: 200, json: async () => ({ paired: true, token: 'short-lived-session' }) };
  });
  assert.deepStrictEqual(paired, { ok: true, token: 'short-lived-session' });
  assert.strictEqual(request.url, 'http://127.0.0.1:18765/pair');
  assert.strictEqual(request.options.headers.Authorization, undefined);
  assert.deepStrictEqual(JSON.parse(request.options.body), { code: 'one-time-code' });

  const resolved = await resolveFolderPath('http://127.0.0.1:18765', 'short-lived-session', 'static', 'mix-id',
    async (url, options) => {
      request = { url, options };
      return { ok: true, status: 200, json: async () => ({ available: true, path: '/host/separate/mix-id' }) };
    });
  assert.deepStrictEqual(resolved, { ok: true, path: '/host/separate/mix-id' });
  assert.strictEqual(request.url, 'http://127.0.0.1:18765/path');

  const launchError = await launchFolder('http://127.0.0.1:18765', 't', 'static', 'id', async () => ({
    ok: false, status: 409, json: async () => ({ opened: false, error: 'Result is no longer published.' }),
  }));
  assert.deepStrictEqual(launchError, { ok: false, error: 'Result is no longer published.', status: 409 });
  const launchStatus = await launchFolder('http://127.0.0.1:18765', 't', 'static', 'id', async () => ({
    ok: false, status: 502, json: async () => { throw new Error('no body'); },
  }));
  assert.deepStrictEqual(launchStatus, { ok: false, error: 'Could not open folder (502).', status: 502 });
  const unreachable = await launchFolder('http://127.0.0.1:18765', 't', 'static', 'id', async () => {
    throw new Error('connection refused');
  });
  assert.strictEqual(unreachable.ok, false);
  assert.match(unreachable.error, /not reachable/);
  const invalid = await launchFolder('http://127.0.0.1:18765', 't', 'static', 'id', async () => ({
    ok: true, status: 200, json: async () => ({}),
  }));
  assert.strictEqual(invalid.ok, false);
  assert.match(invalid.error, /invalid response/);

  const originalNavigator = Object.getOwnPropertyDescriptor(global, 'navigator');
  const originalDocument = Object.getOwnPropertyDescriptor(global, 'document');
  try {
    let copied = '';
    Object.defineProperty(global, 'navigator', {
      configurable: true,
      value: { clipboard: { writeText: async value => { copied = value; } } },
    });
    await copyFolderPath('/host/separate/mix-id');
    assert.strictEqual(copied, '/host/separate/mix-id');

    let removed = false;
    let selected = false;
    let execCommand = '';
    const field = {
      value: '', style: {}, setAttribute() {}, select() { selected = true; },
    };
    Object.defineProperty(global, 'navigator', { configurable: true, value: {} });
    Object.defineProperty(global, 'document', {
      configurable: true,
      value: {
        createElement: tag => {
          assert.strictEqual(tag, 'textarea');
          return field;
        },
        body: { appendChild() {}, removeChild() { removed = true; } },
        execCommand: command => { execCommand = command; return true; },
      },
    });
    await copyFolderPath('/host/separate/fallback');
    assert.strictEqual(field.value, '/host/separate/fallback');
    assert.ok(selected);
    assert.strictEqual(execCommand, 'copy');
    assert.ok(removed);

    Object.defineProperty(global, 'document', {
      configurable: true,
      value: {
        createElement: () => field,
        body: { appendChild() {}, removeChild() {} },
        execCommand: () => false,
      },
    });
    await assert.rejects(() => copyFolderPath('/host/separate/fail'));
  } finally {
    if (originalNavigator) {
      Object.defineProperty(global, 'navigator', originalNavigator);
    } else {
      delete global.navigator;
    }
    if (originalDocument) {
      Object.defineProperty(global, 'document', originalDocument);
    } else {
      delete global.document;
    }
  }

  const noop = () => {};
  assert.strictEqual(renderToStaticMarkup(React.createElement(FolderActionView, {
    show: false, launching: false, canCopy: false, copied: false, onOpen: noop, onCopy: noop,
  })), '');
  const ready = renderToStaticMarkup(React.createElement(FolderActionView, {
    show: true, launching: false, canCopy: false, copied: false, className: 'ml-2', onOpen: noop, onCopy: noop,
  }));
  assert.match(ready, /Open result folder/);
  assert.match(ready, /folder-action/);
  assert.match(ready, /ml-2/);
  assert.doesNotMatch(ready, /Copy Folder Path/);
  assert.doesNotMatch(ready, /Copied/);
  const launching = renderToStaticMarkup(React.createElement(FolderActionView, {
    show: true, launching: true, canCopy: false, copied: false, onOpen: noop, onCopy: noop,
  }));
  assert.match(launching, /Open result folder/);
  assert.match(launching, /disabled/);
  const failed = renderToStaticMarkup(React.createElement(FolderActionView, {
    show: true, launching: false, launchError: 'Local folder helper is not reachable.', canCopy: true, copied: false,
    onOpen: noop, onCopy: noop,
  }));
  assert.match(failed, /Copy Folder Path/);
  assert.match(failed, /role="alert"/);
  assert.match(failed, /Local folder helper is not reachable/);
  const copiedView = renderToStaticMarkup(React.createElement(FolderActionView, {
    show: true, launching: false, launchError: 'failed', canCopy: true, copied: true, onOpen: noop, onCopy: noop,
  }));
  assert.match(copiedView, /Copied/);
  assert.doesNotMatch(copiedView, /Copy Folder Path/);
  assert.strictEqual(renderToStaticMarkup(React.createElement(FolderAction, { kind: 'static', id: 'id' })), '');
  console.log('Folder action eligibility, helper request, copy fallback and markup checks passed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
