'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

test('provider accepts a co-installed application-owned tools directory', async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'codex-provider-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const files = '/data/user/0/com.ai.codex.dev/files';
  const tools = files + '/codex-tools';
  fs.mkdirSync(root, { recursive: true });
  const installation = JSON.stringify({
    filesDir: '/data/user/0/com.ai.codex.dev/files', nativeLibraryDir: '/data/app/example/lib/arm64',
    uid: process.getuid(),
  });
  process.env.CODEX_TOOLS_DIR = tools;
  process.env.CODEX_IME_UID = String(process.getuid());
  process.env.CODEX_WORKSPACE_PROVIDER = '1';
  const originalReadFileSync = fs.readFileSync;
  fs.readFileSync = (filename, ...args) => String(filename).endsWith('installation.json')
    ? installation : originalReadFileSync(filename, ...args);
  t.after(() => { fs.readFileSync = originalReadFileSync; });
  const provider = require('./codex-workspace-provider.cjs');
  const paths = { nodeModulesPath: tools, pythonLibrariesPath: tools };
  const output = provider.integrate({ validatePaths: async value => value, diagnose: async value => value,
    instructions: (_paths, _options) => 'base instructions' }).instructions(paths, {});
  assert.match(output, /Codex Android compatibility distribution|OpenAI Linux ARM64 bundle/);
});
