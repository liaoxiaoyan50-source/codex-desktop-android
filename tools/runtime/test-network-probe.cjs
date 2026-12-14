'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { integrateNetworkProbe } = require('./codex-workspace-provider.cjs');

function options() {
  return Object.freeze({ executablePath: '/usr/local/bin/codex-native',
    args: Object.freeze(['-c', 'fixture=true', 'app-server', '--analytics-default-enabled']),
    cwd: '/home/codex', env: Object.freeze({ CODEX_PHONE_CLIENT_COMPAT: '1',
      CODEX_NATIVE_BOOTSTRAP: '/private/startup.json', CODEX_CLI_PATH: '/usr/local/bin/codex-native' }) });
}
const phone = { platform: 'linux', arch: 'arm64', verifyExecutable: filename => {
  assert.equal(filename, '/usr/lib/chatgpt/resources/codex');
} };

test('only the probe executable changes; config, environment and call arguments are preserved', () => {
  const input = options();
  const context = {};
  let received;
  const probe = integrateNetworkProbe(function (...args) { received = args; assert.equal(this, context); return 42; }, phone);
  assert.equal(probe.call(context, input, '26.1016.51333', { signOut: false }), 42);
  assert.equal(received[0].executablePath, '/usr/lib/chatgpt/resources/codex');
  assert.equal(received[0].env, input.env);
  assert.equal(received[0].args, input.args);
  assert.equal(received[0].cwd, input.cwd);
  assert.deepEqual(received.slice(1), ['26.1016.51333', { signOut: false }]);
  assert.equal(input.executablePath, '/usr/local/bin/codex-native');
});
test('other platforms and architectures keep their original transport', () => {
  for (const runtime of [{ platform: 'win32', arch: 'arm64' }, { platform: 'linux', arch: 'x64' }]) {
    const input = options();
    const probe = integrateNetworkProbe(value => value, { ...runtime, verifyExecutable: () => assert.fail('must not select helper') });
    assert.equal(probe(input), input);
  }
});
test('26.1021 startup command preserves print-config flags and runner timeout', () => {
  const input = { ...options(), args: ['app-server', '--print-startup-config',
    '--startup-client-info', '{"name":"codex_desktop","version":"26.1021.22027"}',
    '--startup-sign-out'] };
  let received;
  const probe = integrateNetworkProbe((...args) => { received = args; }, phone);
  probe(input, 30000);
  assert.equal(received[0].executablePath, '/usr/lib/chatgpt/resources/codex');
  assert.equal(received[0].args, input.args);
  assert.equal(received[0].env, input.env);
  assert.equal(received[1], 30000);
});
test('unselected phone mode or native session leaves the transport alone', () => {
  for (const env of [{}, { CODEX_PHONE_CLIENT_COMPAT: '1' }, { CODEX_NATIVE_BOOTSTRAP: '/private/startup.json' }]) {
    const input = { ...options(), env };
    assert.equal(integrateNetworkProbe(value => value, phone)(input), input);
  }
});
test('custom executable selections are retained', () => {
  const input = { ...options(), executablePath: '/custom/codex' };
  assert.equal(integrateNetworkProbe(value => value, phone)(input), input);
});
test('an unavailable official helper fails instead of consuming the native task session', () => {
  const probe = integrateNetworkProbe(() => assert.fail('must not invoke task launcher'), {
    ...phone, verifyExecutable: () => { throw Error('missing official helper'); } });
  assert.throws(() => probe(options()), /missing official helper/);
});
test('unexpected spawn overrides cannot redirect the configuration probe', () => {
  for (const override of [{ spawnCommand: 'other' }, { spawnArgs: [] }, { wslDistro: 'other' }])
    assert.throws(() => integrateNetworkProbe(() => assert.fail('must not spawn'), phone)({ ...options(), ...override }), /Unsupported/);
});
const { integrateStartupTransportResolver } = require('./codex-workspace-provider.cjs');
test('26.1103 resolver adapts only the fixed startup probe after resolving the official spec', async () => {
  const spec = options(), context = {};
  const input = Object.freeze({ startupCommand: { args: ['--print-startup-config','--startup-client-info','{}','--startup-sign-out'] } });
  let received;
  const resolve = integrateStartupTransportResolver(function (...args) { received=args; assert.equal(this,context); return spec; },phone);
  const output = await resolve.call(context,input,['profile=fixture']);
  assert.equal(output.executablePath,'/usr/lib/chatgpt/resources/codex');
  assert.equal(output.env,spec.env);assert.equal(output.args,spec.args);
  assert.deepEqual(received,[input,['profile=fixture']]);
});
test('26.1103 ordinary tasks, unrelated startup commands and null resolutions keep the native selection', async () => {
  const spec=options();
  for(const input of [{},{startupCommand:{args:['app-server']}},{startupCommand:{args:[]}}])
    assert.equal(await integrateStartupTransportResolver(()=>spec,phone)(input),spec);
  assert.equal(await integrateStartupTransportResolver(()=>null,phone)({startupCommand:{args:['--print-startup-config']}}),null);
});
test('a fresh split installation uses the bundled desktop startup configuration helper', async () => {
  const base = options();
  const spec = { ...base, env: { ...base.env, CODEX_PHONE_DESKTOP_DIR: '/usr/lib/chatgpt' } };
  const resolver = integrateStartupTransportResolver(() => spec, phone);
  const result = await resolver({ startupCommand: { args: ['--print-startup-config'] } });
  assert.equal(result.executablePath, '/usr/lib/chatgpt/resources/codex');
  assert.equal(result.args, spec.args);
  assert.equal(result.env, spec.env);
  assert.equal(result.cwd, spec.cwd);
  assert.equal(await resolver({}), spec);
});
test('bundled desktop path aliases and traversal cannot redirect the startup helper', async () => {
  const base = options();
  for (const desktop of ['/usr/lib/chatgpt/', '/usr/lib/chatgpt/../chatgpt',
    '/usr/lib/chatgpt-other', '/usr/lib/./chatgpt', '/sdcard']) {
    const spec = { ...base, env: { ...base.env, CODEX_PHONE_DESKTOP_DIR: desktop } };
    const resolver = integrateStartupTransportResolver(() => spec, {
      ...phone, verifyExecutable: () => assert.fail('must not select an unapproved helper'),
    });
    await assert.rejects(resolver({ startupCommand: { args: ['--print-startup-config'] } }),
      /Invalid installed desktop directory/);
  }
});
test('an installed desktop update supplies its own startup configuration helper', async () => {
  const desktop = '/usr/local/lib/codex/desktops/26.1117.31558-0123456789abcdef';
  const base = options();
  const spec = { ...base, env: { ...base.env, CODEX_PHONE_DESKTOP_DIR: desktop } };
  const resolver = integrateStartupTransportResolver(() => spec, {
    ...phone, verifyExecutable: filename => assert.equal(filename, desktop + '/resources/codex'),
  });
  const result = await resolver({ startupCommand: { args: ['--print-startup-config'] } });
  assert.equal(result.executablePath, desktop + '/resources/codex');
  assert.equal(await resolver({}), spec);
  const invalid = { ...spec, env: { ...spec.env, CODEX_PHONE_DESKTOP_DIR: '/sdcard' } };
  await assert.rejects(integrateStartupTransportResolver(() => invalid, phone)(
    { startupCommand: { args: ['--print-startup-config'] } }), /Invalid installed desktop directory/);
});
test('26.1103 resolver preserves failures and rejects unexpected startup transports', async () => {
  const input={startupCommand:{args:['--print-startup-config']}};
  await assert.rejects(integrateStartupTransportResolver(()=>{throw Error('resolver failed');},phone)(input),/resolver failed/);
  await assert.rejects(integrateStartupTransportResolver(()=>({...options(),spawnCommand:'other'}),phone)(input),/Unsupported/);
});

const { installProxyAuthentication } = require('./codex-workspace-provider.cjs');

test('proxy authentication answers proxy challenges without trusting a reported target host', async () => {
  const listeners = {};
  const electron = { app: { on(event, fn) { listeners[event] = fn; } } };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'a'.repeat(64) }), true);
  let prevented = 0;
  let called;
  const event = { preventDefault() { prevented++; } };
  listeners.login(event, {}, {}, { isProxy: false, host: '127.0.0.1', port: 4444 }, (...args) => { called = args; });
  assert.equal(prevented, 0);
  assert.equal(called, undefined);
  listeners.login(event, {}, {}, { isProxy: true, host: '127.0.0.1', port: 4444 }, (...args) => { called = args; });
  assert.equal(prevented, 1);
  assert.deepEqual(called, ['codex', 'a'.repeat(64)]);
  // Chromium 26.1120 reports these fields as strings; a strict type check
  // previously meant the challenge was never answered.
  prevented = 0; called = undefined;
  listeners.login(event, {}, {}, { isProxy: true, host: '127.0.0.1', port: '4444' }, (...args) => { called = args; });
  assert.equal(prevented, 1);
  assert.deepEqual(called, ['codex', 'a'.repeat(64)]);
  // Chromium may report the challenged target site instead of the loopback
  // proxy. This launch has exactly one trusted proxy, so host/port must not
  // be used to reject the challenge.
  prevented = 0; called = undefined;
  listeners.login(event, {}, {}, { isProxy: true, host: 'chatgpt.com', port: 443 }, (...args) => { called = args; });
  assert.equal(prevented, 1);
  assert.deepEqual(called, ['codex', 'a'.repeat(64)]);
});

test('a refused auth challenge is recorded, so silence is distinguishable from no event', async () => {
  const listeners = {};
  const electron = { app: { on(event, fn) { listeners[event] = fn; } } };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'd'.repeat(64) }), true);
  const lines = [];
  const original = console.error;
  console.error = (...args) => { lines.push(args.join(' ')); };
  let called;
  try {
    // A non-proxy basic-auth challenge must still be observed. Run84/Run85 logs
    // showed zero answered challenges, and the handler was silent when it
    // refused, so "no event" and "event refused" were indistinguishable.
    listeners.login({ preventDefault() {} }, {}, {}, { isProxy: false, host: 'chatgpt.com', port: 443 }, (...args) => { called = args; });
  } finally { console.error = original; }
  assert.equal(called, undefined, 'a non-proxy challenge must not receive the proxy token');
  assert.ok(lines.some(line => line.includes('[codex-proxy] observed auth challenge')),
    'a refused challenge must leave a diagnostic line');
});

test('proxy authentication binds the webContents login event as well as the app event', async () => {
  const app = {}, contentLogin = [], sessionLogin = [];
  const existing = {
    session: { on(event, fn) { if (event === 'login') sessionLogin.push(fn); } },
    on(event, fn) { if (event === 'login') contentLogin.push(fn); },
  };
  const electron = {
    app: { on(event, fn) { (app[event] ||= []).push(fn); }, isReady: () => true },
    session: { defaultSession: { on(event, fn) { if (event === 'login') sessionLogin.push(fn); } } },
    webContents: { getAllWebContents: () => [existing] },
  };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'c'.repeat(64) }), true);
  assert.equal(sessionLogin.length, 2); // default session + existing content session
  assert.equal(contentLogin.length, 1); // existing webContents login
  let called;
  contentLogin[0]({}, {}, {}, { isProxy: true, host: 'chatgpt.com', port: 443 }, (...args) => { called = args; });
  assert.deepEqual(called, ['codex', 'c'.repeat(64)]);
  let newContentLogin = [];
  const created = {
    session: { on(event, fn) { if (event === 'login') sessionLogin.push(fn); } },
    on(event, fn) { if (event === 'login') newContentLogin.push(fn); },
  };
  for (const fn of app['web-contents-created'] || []) fn({}, created);
  assert.equal(newContentLogin.length, 1);
  called = undefined;
  newContentLogin[0]({}, {}, {}, { isProxy: true, host: 'statsig.anthropic.com', port: 443 }, (...args) => { called = args; });
  assert.deepEqual(called, ['codex', 'c'.repeat(64)]);
});

test('proxy authentication also listens on a session and a future webContents', () => {
  const app = {}, sessionLogin = [], contentLogin = [];
  const electron = {
    app: { on(event, fn) { (app[event] ||= []).push(fn); } },
    session: { defaultSession: { on(event, fn) { if (event === 'login') sessionLogin.push(fn); } } },
  };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'a'.repeat(64) }), true);
  assert.equal(sessionLogin.length, 1);
  for (const created of app['web-contents-created'] || [])
    created({}, { session: { on(event, fn) { if (event === 'login') contentLogin.push(fn); } } });
  assert.equal(contentLogin.length, 1);
  for (const handle of [...sessionLogin, ...contentLogin]) {
    let called;
    handle({ preventDefault() {} }, {}, {}, { isProxy: true, host: '127.0.0.1', port: 4444 }, (...args) => { called = args; });
    assert.deepEqual(called, ['codex', 'a'.repeat(64)]);
  }
});

test('proxy authentication pins the renderer session to the loopback endpoint', async () => {
  const calls = [];
  const session = {
    on() {},
    async setProxy(options) { calls.push(options); },
  };
  const electron = {
    app: { on() {}, isReady: () => true },
    session: { defaultSession: session },
    webContents: { getAllWebContents: () => [] },
  };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'a'.repeat(64) }), true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, [{ mode: 'fixed_servers', proxyRules: 'http://127.0.0.1:4444', proxyBypassRules: '<-loopback>' }]);
});

test('proxy authentication tolerates a wrapped session without setProxy', async () => {
  const app = {};
  const listens = [];
  const electron = {
    app: { on(event, fn) { (app[event] ||= []).push(fn); }, isReady: () => true },
    session: { defaultSession: { on(event, fn) { listens.push(fn); } } },
    webContents: { getAllWebContents: () => [] },
  };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1', CODEX_NETWORK_PROXY: '127.0.0.1:4444', CODEX_NETWORK_PROXY_TOKEN: 'a'.repeat(64) }), true);
  await new Promise(resolve => setImmediate(resolve));
  let called;
  listens[0]({}, {}, {}, { isProxy: true, host: '127.0.0.1', port: '4444' }, (...args) => { called = args; });
  assert.deepEqual(called, ['codex', 'a'.repeat(64)]);
});

test('proxy authentication refuses missing configuration without mutating electron', () => {
  const electron = { app: { on() { throw new Error('must not register'); } } };
  assert.equal(installProxyAuthentication(electron, { CODEX_PHONE_CLIENT_COMPAT: '1' }), false);
});