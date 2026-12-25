'use strict';
// official-catalog must not run the local Codex bundle's check scripts against
// an official distribution, and must still rewrite launch paths for Android.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function fakeArm64Elf(file) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const buffer = Buffer.alloc(64, 0);
  buffer[0] = 0x7f; buffer[1] = 0x45; buffer[2] = 0x4c; buffer[3] = 0x46;
  buffer[4] = 2; buffer[5] = 1;
  buffer.writeUInt16LE(183, 18);
  fs.writeFileSync(file, buffer, { mode: 0o755 });
}

test('official-catalog validate keeps official runtime installed without Codex-only checks', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'codex-catalog-test-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const runtimeRoot = path.join(root, 'codex-primary-runtime');
  fakeArm64Elf(path.join(runtimeRoot, 'dependencies/node/bin/node'));
  fakeArm64Elf(path.join(runtimeRoot, 'dependencies/python/bin/python3'));
  fs.writeFileSync(path.join(runtimeRoot, 'runtime.json'), JSON.stringify({
    provider: 'OpenAI', bundleVersion: '26.1213.12000', targetPlatform: 'linux', targetArch: 'arm64',
  }));
  // Deliberately omit workspace-python-check.py dependencies; if validate ran
  // those scripts it would fail and report installed: false.
  const config = path.join(root, 'provider.json');
  fs.writeFileSync(config, JSON.stringify({
    schema: 'codex.workspace-provider.v1', source: 'official-catalog',
    targetPlatform: 'linux', targetArch: 'arm64',
  }));
  process.env.CODEX_WORKSPACE_PROVIDER = '1';
  const originalRead = fs.readFileSync;
  const originalLstat = fs.lstatSync;
  fs.readFileSync = (filename, ...args) => String(filename) === '/usr/local/share/codex/workspace-runtime/provider.json'
    ? originalRead(config, ...args) : originalRead(filename, ...args);
  fs.lstatSync = (filename, ...args) => String(filename) === '/usr/local/share/codex/workspace-runtime/provider.json'
    ? originalLstat(config, ...args) : originalLstat(filename, ...args);
  t.after(() => { fs.readFileSync = originalRead; fs.lstatSync = originalLstat; delete process.env.CODEX_WORKSPACE_PROVIDER; });

  const provider = require('./codex-workspace-provider.cjs');
  const original = {
    validatePaths: async options => ({ runtimeRoot: options.runtimeRoot, paths: true }),
    diagnose: async () => ({ installed: true, bundleVersion: '26.1213.12000', problems: [] }),
    instructions: (p) => JSON.stringify(p),
  };
  const wrapped = provider.integrate(original);
  const diag = await wrapped.diagnose({ runtimeRoot });
  assert.equal(diag.installed, true, JSON.stringify(diag));
  assert.equal(diag.problems.length, 0);
  // validatePaths must also pass for an official bundle.
  const validated = await wrapped.validatePaths({ runtimeRoot, targetPlatform: 'linux' });
  assert.equal(validated.paths, true);
});
