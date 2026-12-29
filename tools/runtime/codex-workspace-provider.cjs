'use strict';
// Codex's explicitly branded local distribution. The upstream install,
// checksum, atomic activation, rollback and post-install paths remain in use.
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const crypto = require('node:crypto');
const { pipeline } = require('node:stream/promises');
const { Transform } = require('node:stream');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const run = promisify(execFile);
const CONFIG = '/usr/local/share/codex/workspace-runtime/provider.json';

function officialUrl(value) {
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password ||
      !['persistent.oaistatic.com', 'oaisidekickupdates.blob.core.windows.net'].includes(url.hostname))
    throw Error('The official workspace source must use a trusted OpenAI HTTPS origin');
  return url.toString();
}

function readConfig(filename = CONFIG) {
  const state = fs.lstatSync(filename);
  if (!state.isFile() || state.size > 65536) throw Error('Invalid Codex dependency provider configuration');
  const value = JSON.parse(fs.readFileSync(filename, 'utf8'));
  if (value.schema === 'codex.workspace-provider.v1' && value.source === 'official-manifest') {
    officialUrl(value.manifestUrl);
    return value;
  }
  if (value.schema === 'codex.workspace-provider.v1' && value.source === 'official-catalog') return value;
  if (value.schema !== 'codex.workspace-provider.v1' || value.source !== 'codex-local' || value.targetPlatform !== 'linux' ||
      value.targetArch !== 'arm64' || !/^Codex-ARM64-[\d.]+$/.test(value.bundleVersion) ||
      !/^[a-f0-9]{64}$/.test(value.archiveSha256) ||
      path.dirname(value.archivePath) !== path.dirname(filename) ||
      !/^codex-workspace-[\d.]+\.tar\.gz$/.test(path.basename(value.archivePath))) {
    throw Error('Invalid Codex ARM64 dependency distribution descriptor');
  }
  return value;
}

function selected(target) {
  return process.env.CODEX_WORKSPACE_PROVIDER === '1' &&
    (target?.platform ?? process.platform) === 'linux' &&
    ['arm64', 'aarch64'].includes(target?.arch ?? process.arch);
}

function manifest(config) {
  return { archiveName: path.basename(config.archivePath), archiveSha256: config.archiveSha256,
    archiveUrl: 'codex-workspace:' + config.bundleVersion, bundleFormatVersion: 2,
    bundleVersion: config.bundleVersion, format: 'tar.gz', runtimeRootDirectoryName: 'codex-primary-runtime',
    targetPlatform: 'linux', targetArch: 'arm64' };
}

async function copyArchive(url, destination, progress, signal, config) {
  if (url !== manifest(config).archiveUrl) throw Error('Unknown Codex dependency distribution');
  signal?.throwIfAborted();
  const handle = await fsp.open(config.archivePath, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
  try {
    const state = await handle.stat();
    if (!state.isFile()) throw Error('Codex dependency archive is not a regular file');
    let copied = 0;
    const count = new Transform({ transform(chunk, encoding, done) {
      copied += chunk.length;
      progress?.({ downloadedBytes: copied, totalBytes: state.size });
      done(null, chunk);
    } });
    await pipeline(handle.createReadStream({ autoClose: false }), count,
      fs.createWriteStream(destination, { flags: 'wx', mode: 0o600 }), { signal });
  } finally { await handle.close(); }
}

async function validate(root, { execute = false } = {}) {
  const metadata = JSON.parse(await fsp.readFile(path.join(root, 'runtime.json'), 'utf8'));
  const local = metadata.provider === 'Codex';
  if (metadata.targetArch != null && !['arm64', 'aarch64'].includes(metadata.targetArch) ||
      metadata.targetPlatform != null && metadata.targetPlatform !== 'linux')
    throw Error('The installed workspace tools target another platform');
  if (!local && !['official-manifest', 'official-catalog'].includes(readConfig().source))
    throw Error('The installed workspace provider does not match its configured source');
  for (const executable of ['dependencies/node/bin/node', 'dependencies/python/bin/python3']) {
    const handle = await fsp.open(path.join(root, executable), 'r');
    try {
      const header = Buffer.alloc(20);
      const { bytesRead } = await handle.read(header, 0, header.length, 0);
      if (bytesRead !== 20 || header[0] !== 0x7f || header.toString('ascii', 1, 4) !== 'ELF' || header[4] !== 2 ||
          header[5] !== 1 || header.readUInt16LE(18) !== 183)
        throw Error('Workspace executable is not Linux ARM64 ELF: ' + executable);
    } finally { await handle.close(); }
  }
  const inventory = local ? JSON.parse(await fsp.readFile(path.join(root, 'codex-integrity.json'), 'utf8')) : { requiredFiles: [] };
  for (const item of inventory.requiredFiles) {
    const filename = path.resolve(root, item.path);
    if (!filename.startsWith(path.resolve(root) + path.sep)) throw Error('Unsafe dependency integrity path');
    const info = await fsp.lstat(filename);
    if (!info.isFile() || info.size !== item.bytes) throw Error('Missing or damaged workspace dependency: ' + item.path);
    const actual = crypto.createHash('sha256').update(await fsp.readFile(filename)).digest('hex');
    if (actual !== item.sha256) throw Error('Workspace dependency checksum differs: ' + item.path);
  }
  if (execute && local) {
    // Only the local Codex compatibility distribution ships checks/* with its
    // artifact_tool_v2/LibreOffice expectations; official-catalog bundles are
    // validated by their own official paths above.
    const environment = { ...process.env, PYTHONHOME: path.join(root, 'dependencies/python'),
      PYTHONPATH: '', PYTHONDONTWRITEBYTECODE: '1',
      PATH: [path.join(root, 'dependencies/node/bin'), path.join(root, 'dependencies/bin/fallback'),
        '/usr/local/bin', '/usr/bin', '/bin'].join(':'),
      NODE_PATH: path.join(root, 'dependencies/node/node_modules') };
    const receipts = [];
    for (const [executable, script] of [
      ['dependencies/node/bin/node', 'checks/workspace-node-check.cjs'],
      ['dependencies/python/bin/python3', 'checks/workspace-python-check.py'],
      ['dependencies/python/bin/python3', 'checks/workspace-render-check.py']]) {
      try {
        const result = await run(path.join(root, executable), [path.join(__dirname, path.basename(script)), root], {
          env: environment, timeout: 45000, maxBuffer: 262144, cwd: root, killSignal: 'SIGKILL' });
        const lines = result.stdout.trim().split('\n');
        const receipt = JSON.parse(lines.at(-1));
        if (receipt.passed !== true) throw Error('The executable check did not pass');
        receipts.push(receipt);
      } catch (error) {
        throw Error('Codex execution check failed (' + executable + '): ' +
          String(error.stderr || error.message).slice(-6000));
      }
    }
    const directory = path.join(os.homedir(), '.local/state/codex-workspace');
    await fsp.mkdir(directory, { recursive: true, mode: 0o700 });
    await fsp.writeFile(path.join(directory, 'last-validation.json'),
      JSON.stringify({ at: new Date().toISOString(), bundleVersion: metadata.bundleVersion, receipts }), { mode: 0o600 });
  }
  return metadata;
}

function nativeInstructions(paths, options, original) {
  if (process.env.CODEX_TERMUX === '1') {
    return termuxEnvironmentInstructions();
  }
  if (!selected()) return original(paths, options);
  const toolsDirectory = process.env.CODEX_TOOLS_DIR;
  if (typeof toolsDirectory !== 'string' ||
      !/^\/data\/(?:data|user\/\d+)\/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\/files\/codex-tools$/.test(toolsDirectory))
    throw Error('Codex Android application identity is unavailable');
  const config = JSON.parse(fs.readFileSync(path.join(toolsDirectory, 'installation.json'), 'utf8'));
  if (config.uid !== Number(process.env.CODEX_IME_UID) ||
      path.resolve(config.filesDir, 'codex-tools') !== path.resolve(toolsDirectory))
    throw Error('Codex dependency identity differs');
  const physical = guest => guest.startsWith(config.filesDir + '/') ? guest :
    path.join(config.filesDir, 'debian', guest);
  const bin = path.join(config.filesDir, 'codex-tools/bin');
  return original({ ...paths, nodePath: path.join(bin, 'workspace-node'),
    pythonPath: path.join(bin, 'workspace-python3'), pnpmPath: path.join(bin, 'pnpm'),
    gitPath: path.join(bin, 'git'), python3Path: path.join(bin, 'python3'),
    nodeModulesPath: physical(paths.nodeModulesPath),
    pythonLibrariesPath: physical(paths.pythonLibrariesPath), overrideBinPath: bin, fallbackBinPath: bin }, options) +
    '\n\nProvider: Codex Linux ARM64 compatibility distribution. ' +
    'The executable launchers enter the app-private Debian environment under the ordinary Android application UID. ' +
    'Use the physical task directory as cwd. python3, pip3, rg, npm, make, pdfinfo, pdftoppm and workspace-* commands are available in codex-tools/bin. ' +
    'Device Root operations use the separately authorized Android device bridge.';
}

const TERMUX_INSTRUCTIONS_START = '<codex_android_termux_environment>';
const TERMUX_INSTRUCTIONS_END = '</codex_android_termux_environment>';

function termuxEnvironmentInstructions(env = process.env) {
  const prefix = env.CODEX_TERMUX_PREFIX;
  if (typeof prefix !== 'string' || !/^\/data\/(?:data|user\/\d+)\/[A-Za-z0-9_.]+\/env\/usr$/.test(prefix))
    throw Error('The embedded Termux prefix is unavailable');
  return `${TERMUX_INSTRUCTIONS_START}\n` +
    'Project commands run in the embedded Android Termux environment under the ordinary application UID.\n' +
    `PREFIX=${prefix}. Shell: ${prefix}/bin/bash. Package manager: ${prefix}/bin/pkg (${prefix}/bin/apt-get).\n` +
    `Node.js: ${prefix}/bin/node. Python: ${prefix}/bin/python3. Git: ${prefix}/bin/git. Search: ${prefix}/bin/rg.\n` +
    'This is the Termux embedded in this Codex app; access to a separate com.termux app is unnecessary. ' +
    'HOME, CODEX_HOME, and script files may be stored under files/debian; their location does not change the command runtime. ' +
    'The env/tmp directory belongs to embedded Termux. Use the physical project directory as cwd.\n' +
    'Before installing dependencies or choosing a build toolchain, check PREFIX, command -v, and tool versions. ' +
    'Use Android/Termux-compatible native dependencies; a Linux ARM64 glibc binary is not automatically compatible with Android/Bionic. ' +
    'Diagnose package or build failures in Termux before considering another environment.\n' +
    'Debian/PRoot hosts the desktop interface. Do not enter it, install project dependencies there, or invoke a PRoot wrapper ' +
    'unless the user explicitly requests Debian execution. Do not infer Debian execution merely from HOME or a storage path. ' +
    'Include these runtime facts and rules in delegated tasks; child agents use the same embedded Termux runtime. ' +
    'Device Root operations use the separately authorized Android bridge.\n' + TERMUX_INSTRUCTIONS_END;
}

function appendTermuxEnvironment(instructions, env) {
  // Refresh our own section without accumulating stale prefixes on resume/fork.
  // Everything outside this managed section remains the caller's instructions.
  const section = /<codex_android_termux_environment>[\s\S]*?<\/codex_android_termux_environment>/g;
  const current = termuxEnvironmentInstructions(env);
  let refreshed = false;
  const result = instructions.replace(section, () => {
    if (refreshed) return '';
    refreshed = true;
    return current;
  });
  return refreshed ? result : (instructions ? instructions + '\n\n' : '') + current;
}

function termuxRuntimePaths(paths, options) {
  // Both the browser and artifact MCPs launch the desktop GNU REPL. Newer
  // desktop resolvers pass options, older adapters pass the environment itself.
  // Keep this boundary compatible with already adapted app.asar installations.
  const env = options?.env ?? (options?.CODEX_TERMUX != null ? options : process.env);
  if (env.CODEX_TERMUX !== '1') return paths;
  return { ...paths, nodeReplPath: null, nodeReplPathSource: 'termux-native' };
}

// Translate only Android's primary-storage aliases at the local desktop
// request-preparation boundary. Do not resolve user-created symlinks or alter
// tool input, approval decisions, saved chats, or remote-host requests.
function termuxProjectParams(method, params, hostConfig, env = process.env) {
  if (env.CODEX_TERMUX !== '1' || hostConfig?.kind !== 'local' || !params ||
      !['thread/start', 'thread/resume', 'thread/fork', 'turn/start', 'turn/steer'].includes(method)) return params;
  const storage = env.CODEX_TERMUX_SHARED_STORAGE;
  if (typeof storage !== 'string' || !/^\/storage\/emulated\/\d+$/.test(storage)) return params;
  const physical = value => {
    if (typeof value !== 'string') return value;
    for (const alias of ['/sdcard', '/storage/self/primary']) {
      if (value === alias || value.startsWith(alias + '/')) return storage + value.slice(alias.length);
    }
    return value;
  };
  const roots = values => Array.isArray(values) ? values.map(physical) : values;
  const result = { ...params };
  if (typeof params.cwd === 'string') result.cwd = physical(params.cwd);
  if (params.sandboxPolicy?.type === 'workspaceWrite') {
    result.sandboxPolicy = { ...params.sandboxPolicy };
    if (Array.isArray(params.sandboxPolicy.writableRoots))
      result.sandboxPolicy.writableRoots = roots(params.sandboxPolicy.writableRoots);
  }
  if (params.config && typeof params.config === 'object' && !Array.isArray(params.config)) {
    const config = result.config = { ...params.config };
    const key = 'sandbox_workspace_write.writable_roots';
    if (Array.isArray(config[key])) config[key] = roots(config[key]);
    if (Array.isArray(config.sandbox_workspace_write?.writable_roots))
      config.sandbox_workspace_write = { ...config.sandbox_workspace_write,
        writable_roots: roots(config.sandbox_workspace_write.writable_roots) };
  }
  return result;
}

// Run after the desktop has finished preparing its real outgoing request.
// Thread instructions persist in the native backend and are inherited by child
// configs. Never add unsupported developerInstructions fields to turn requests.
function termuxRequestParams(method, params, hostConfig, env = process.env) {
  if (params?.deferredEnvironment === true || (Array.isArray(params?.environments) && params.environments.length)) return params;
  const normalized = termuxProjectParams(method, params, hostConfig, env);
  if (env.CODEX_TERMUX !== '1' || hostConfig?.kind !== 'local' || !params ||
      !['thread/start', 'thread/resume', 'thread/fork', 'turn/start', 'turn/steer'].includes(method)) return normalized;
  if (method === 'turn/start' || method === 'turn/steer') {
    // Native resume can retain the developer message already saved in history.
    // The desktop builds a complete application-context map (including client
    // time) for ordinary turns, so merge our live runtime facts into that map.
    // Omitted/null context means "keep the current set" in the upstream
    // protocol: preserve that meaning rather than replacing it with just ours.
    const context = params.additionalContext;
    if (!context || typeof context !== 'object' || Array.isArray(context)) return normalized;
    return { ...normalized, additionalContext: { ...context,
      codex_android_termux_environment: { kind: 'application', value: termuxEnvironmentInstructions(env) } } };
  }
  if (typeof params.developerInstructions === 'string')
    return { ...normalized, developerInstructions: appendTermuxEnvironment(params.developerInstructions, env) };
  if (method === 'thread/start' && params.developerInstructions == null) {
    const configured = params.config?.developer_instructions;
    return { ...normalized, developerInstructions: appendTermuxEnvironment(typeof configured === 'string' ? configured : '', env) };
  }
  // Missing instructions on a background resume/fork mean "inherit". Replacing
  // them with just our section would discard the existing desktop/user context.
  return normalized;
}

function integrate(original) {
  if (!selected()) return original;
  return {
    ...original,
    resolveManifest: async args => {
      if (!selected(args.target)) return original.resolveManifest(args);
      const config = readConfig();
      if (config.source === 'official-catalog') return original.resolveManifest(args);
      if (config.source === 'official-manifest') {
        const value = await args.fetchManifest(officialUrl(config.manifestUrl), args.signal);
        if (!value || !/^[a-fA-F0-9]{64}$/.test(value.archiveSha256) ||
            typeof value.bundleVersion !== 'string' || !value.bundleVersion.trim() ||
            value.bundleFormatVersion !== 2 ||
            value.runtimeRootDirectoryName != null && value.runtimeRootDirectoryName !== 'codex-primary-runtime' ||
            value.targetArch != null && !['arm64', 'aarch64'].includes(value.targetArch) ||
            value.targetPlatform != null && value.targetPlatform !== 'linux' ||
            value.format != null && !['tar.gz', 'tar.xz'].includes(value.format) ||
            value.archiveName != null && (path.basename(value.archiveName) !== value.archiveName || value.archiveName.includes('\\')))
          throw Error('The official manifest is not compatible with the Codex ARM64 bundle contract');
        officialUrl(value.archiveUrl);
        return value;
      }
      return manifest(config);
    },
    downloadFile: (url, ...args) => url.startsWith('codex-workspace:') ?
      copyArchive(url, args[0], args[1], args[2], readConfig()) : original.downloadFile(url, ...args),
    validatePaths: async options => {
      const paths = await original.validatePaths(options);
      if (process.env.CODEX_TERMUX !== '1' && selected({ platform: options.targetPlatform, arch: process.arch })) {
        const staging = path.basename(path.dirname(options.runtimeRoot)) === 'payload' &&
          path.basename(path.dirname(path.dirname(options.runtimeRoot))).startsWith('codex-runtime-install-');
        await validate(options.runtimeRoot, { execute: staging });
      }
      return paths;
    },
    diagnose: async options => {
      const result = await original.diagnose(options);
      if (process.env.CODEX_TERMUX === '1') return result;
      if (!result.installed) return result;
      const root = options?.runtimeRoot ?? path.join(options?.installRoot ?? path.join(os.homedir(), '.cache/codex-runtimes'), 'codex-primary-runtime');
      try { await validate(root, { execute: true }); return result; }
      catch (error) { return { ...result, installed: false, instructions: null, problems: [error.message] }; }
    },
    instructions: (paths, options) => nativeInstructions(paths, options, original.instructions)
  };
}

// The reviewed clients probe network requirements/configuration before
// creating its task connection. That short-lived probe must not acquire and
// close the task executor's one-shot native bootstrap. Only that fixed probe
// function receives this adapter (26.1016: Qc; 26.1021: xl, the dedicated
// --print-startup-config runner); ordinary task transports are unchanged.
function integrateNetworkProbe(original, runtime = {}) {
  const platform = runtime.platform ?? process.platform;
  const arch = runtime.arch ?? process.arch;
  const verifyExecutable = runtime.verifyExecutable ?? (filename => {
    if (!fs.lstatSync(filename).isFile()) throw Error('Official configuration probe is not a regular executable');
    fs.accessSync(filename, fs.constants.X_OK);
  });
  return function (options, ...args) {
    const env = options?.env;
    if (platform !== 'linux' || !['arm64', 'aarch64'].includes(arch) ||
        env?.CODEX_PHONE_CLIENT_COMPAT !== '1' || !env.CODEX_NATIVE_BOOTSTRAP ||
        options.executablePath !== '/usr/local/bin/codex-native') {
      return original.call(this, options, ...args);
    }
    if (options.spawnCommand != null || options.spawnArgs != null || options.wslDistro != null)
      throw Error('Unsupported startup configuration probe transport');
    const desktop = env.CODEX_PHONE_DESKTOP_DIR;
    if (desktop !== undefined && desktop !== '/usr/lib/chatgpt' &&
        !/^\/usr\/local\/lib\/codex\/desktops\/[0-9]{2}\.[0-9]{4}\.[0-9]{4,6}-[a-f0-9]{16}$/.test(desktop))
      throw Error('Invalid installed desktop directory');
    const executablePath = path.posix.join(desktop ?? '/usr/lib/chatgpt', 'resources/codex');
    verifyExecutable(executablePath);
    // Preserve the real CLI options, configuration layers, auth policy and
    // environment. The bundled official program has no Codex native-session
    // extension. The original probe reads startup configuration/requirements
    // and optionally performs its existing policy-directed sign-out.
    return original.call(this, { ...options, executablePath }, ...args);
  };
}

// 26.1103 resolves a launch specification before its dedicated startup runner.
// Adapt only the fixed print-config probe after the official resolver succeeds.
function integrateStartupTransportResolver(original, runtime = {}) {
  const selectProbe = integrateNetworkProbe(value => value, runtime);
  return async function (options, ...args) {
    const result = await original.call(this, options, ...args);
    if (!result || options?.startupCommand?.args?.[0] !== '--print-startup-config') return result;
    return selectProbe(result);
  };
}

// The desktop onboarding mode also controls geometry, independently of the
// rendered route. Keep login/welcome content but use normal window geometry.
function phoneWindowMode(value, env = process.env) {
  return env.CODEX_PHONE_CLIENT_COMPAT === '1' && value?.mode === 'onboarding' ?
    { ...value, mode: 'app' } : value;
}

// Enter Electron's own fullscreen mode (the F11 menu role), once per main window.
// EWMH alone only changes the outer X11 window and can leave the client chrome visible.
function installPhoneFullscreen(electron, env = process.env) {
  if (env.CODEX_PHONE_CLIENT_COMPAT !== '1') return false;
  const { app, BrowserWindow } = electron;
  const installed = Symbol.for('codex.phoneFullscreen.v1');
  if (app[installed]) return true;
  app[installed] = true;
  const tracked = new WeakSet();
  const applied = new WeakSet();
  function track(window) {
    if (!window || window.isDestroyed() || tracked.has(window) || !window.webContents) return;
    tracked.add(window);
    const contents = window.webContents;
    let queued = false;
    const detach = () => {
      window.removeListener('ready-to-show', enter);
      window.removeListener('show', enter);
      window.removeListener('focus', enter);
      window.removeListener('enter-full-screen', confirmed);
      contents.removeListener('did-finish-load', enter);
    };
    function confirmed() {
      applied.add(window);
      detach();
    }
    function enter() {
      if (queued || applied.has(window) || window.isDestroyed() || contents.isDestroyed()) return;
      // New clients paint hidden startup windows before restoring their geometry.
      // Wait for mapping, then run after the client's show/maximize listeners.
      if (!window.isVisible() || window.isMinimized() || window.isFullScreenable?.() === false) return;
      if (window.getParentWindow?.() || window.isModal?.()) return;
      let url;
      try { url = new URL(contents.getURL()); } catch { return; }
      // Never fullscreen auth popups, DevTools, or the client's embedded browser.
      if (url.protocol !== 'app:' || url.hostname !== '-' || url.pathname !== '/index.html') return;
      queued = true;
      setImmediate(() => {
        queued = false;
        if (applied.has(window) || window.isDestroyed() || contents.isDestroyed()) return;
        if (!window.isVisible() || window.isMinimized() || window.isFullScreenable?.() === false) return;
        let current;
        try { current = new URL(contents.getURL()); } catch { return; }
        if (current.protocol !== 'app:' || current.hostname !== '-' || current.pathname !== '/index.html' ||
            window.getParentWindow?.() || window.isModal?.()) return;
        try {
          if (!window.isFullScreen()) window.setFullScreen(true);
          // A successful setter call is not an acknowledgement from X11.
          // Keep listening if the window manager has not accepted it yet.
          if (window.isFullScreen()) confirmed();
        } catch {
          console.warn('[codex-phone-window] Fullscreen request unavailable');
        }
      });
    }
    contents.on('did-finish-load', enter);
    window.on('ready-to-show', enter);
    window.on('show', enter);
    window.on('focus', enter);
    window.on('enter-full-screen', confirmed);
    window.once('closed', detach);
    enter();
  }
  app.on('browser-window-created', (_event, window) => track(window));
  const existing = () => BrowserWindow.getAllWindows().forEach(track);
  if (app.isReady()) existing(); else app.once('ready', existing);
  return true;
}


// Chromium ignores credentials embedded in a --proxy-server URL. The launch
// arguments and HTTP(S)_PROXY values carry only the loopback endpoint; supply
// this launch's token when Chromium raises the proxy's Basic challenge. The
// loopback endpoint admits the public Internet and refuses private, loopback,
// link-local, multicast and single-label destinations.
function installProxyAuthentication(electron, env = process.env) {
  if (env.CODEX_PHONE_CLIENT_COMPAT !== '1') return false;
  const endpoint = env.CODEX_NETWORK_PROXY;
  const token = env.CODEX_NETWORK_PROXY_TOKEN;
  if (typeof endpoint !== 'string' || !/^127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(endpoint) ||
      typeof token !== 'string' || !/^[a-f0-9]{64}$/.test(token) || !electron.app) return false;
  const installed = Symbol.for('codex.proxyAuthentication.v3');
  if (electron.app[installed]) return true;
  electron.app[installed] = true;

  // Electron can report a proxy challenge whose `host` is the target site
  // (for example chatgpt.com:443), not this launch's loopback proxy. The app
  // only installs one trusted proxy for this guest, so an `isProxy` challenge
  // must be answered regardless of the reported host. Keep a header fallback
  // for Electron revisions that omit `isProxy` on proxy auth.
  const hasProxyChallenge = details => {
    const headers = details?.responseHeaders;
    if (!headers || typeof headers !== 'object') return false;
    return Object.keys(headers).some(name => name.toLowerCase() === 'proxy-authenticate');
  };
  const answered = new WeakSet();
  const safe = value => typeof value === 'string' || typeof value === 'number' ? String(value).slice(0, 80) : '';
  const answer = (event, _webContents, details, authInfo, callback) => {
    const usable = Boolean(authInfo) && typeof callback === 'function';
    const headerChallenge = hasProxyChallenge(details);
    const proxy = authInfo?.isProxy === true;
    console.error('[codex-proxy] observed auth challenge host=' + safe(authInfo?.host) +
      ' port=' + safe(authInfo?.port) + ' scheme=' + safe(authInfo?.scheme) +
      ' reportedProxy=' + String(authInfo?.isProxy) +
      ' headerChallenge=' + String(headerChallenge) + ' usable=' + String(usable));
    if (!usable) return false;
    if (!proxy && !headerChallenge) return false;
    if (answered.has(callback)) return true;
    answered.add(callback);
    if (event && typeof event.preventDefault === 'function') event.preventDefault();
    console.error('[codex-proxy] answering proxy challenge host=' + safe(authInfo.host) +
      ' port=' + safe(authInfo.port) + ' scheme=' + safe(authInfo.scheme) +
      ' reportedProxy=' + String(authInfo.isProxy));
    callback('codex', token);
    return true;
  };
  const login = (event, webContents, details, authInfo, callback) =>
    answer(event, webContents, details, authInfo, callback);

  electron.app.on('login', login);

  const sessions = new WeakSet();
  const contentsBound = new WeakSet();
  const attachSession = session => {
    if (!session || sessions.has(session) || typeof session.on !== 'function') return;
    sessions.add(session);
    session.on('login', login);
  };
  const bindContents = contents => {
    if (!contents) return;
    attachSession(contents.session);
    if (!contentsBound.has(contents) && typeof contents.on === 'function') {
      contentsBound.add(contents);
      contents.on('login', login);
    }
  };

  attachSession(electron.session?.defaultSession);
  for (const contents of electron.webContents?.getAllWebContents?.() ?? []) bindContents(contents);
  electron.app.on('web-contents-created', (_event, contents) => bindContents(contents));

  // Chromium's Linux proxy resolver drops proxy authentication parameters and
  // its CONNECT path does not emit Electron's login event for a bare 407. Keep
  // the loopback endpoint (the chroot guest cannot connect directly), and let
  // the proxy admit public Internet CONNECT while refusing private targets.
  const pinned = new WeakSet();
  const pin = async session => {
    if (!session || pinned.has(session)) return;
    pinned.add(session);
    try {
      const setProxy = typeof session.setProxy === 'function'
        ? session.setProxy.bind(session)
        : undefined;
      if (typeof setProxy !== 'function') {
        // Electron may wrap the Session object; the command-line proxy switch
        // still routes requests.
        console.error('[codex-proxy] optional session proxy pin unavailable');
        return;
      }
      await setProxy({
        mode: 'fixed_servers',
        proxyRules: 'http://' + endpoint,
        proxyBypassRules: '<-loopback>',
      });
      console.error('[codex-proxy] pinned fixed proxy');
    } catch (error) {
      console.error('[codex-proxy] session proxy pin failed: ' + (error?.message ?? error));
    }
  };
  const pinAll = () => {
    if (electron.session?.defaultSession) pin(electron.session.defaultSession);
    for (const contents of electron.webContents?.getAllWebContents?.() ?? []) pin(contents.session);
  };
  if (electron.app.isReady?.()) pinAll();
  else if (typeof electron.app.once === 'function') electron.app.once('ready', pinAll);
  electron.app.on('web-contents-created', (_event, contents) => pin(contents?.session));
  return true;
}

if (process.versions.electron && process.type === 'browser' && process.env.CODEX_PHONE_CLIENT_COMPAT === '1') {
  installPhoneFullscreen(require('electron'));
  installProxyAuthentication(require('electron'));
}

// Keep the existing ASAR adapter's entry point and reviewed bytes unchanged.
// Older installed adaptations receive the same complete request preparation.
module.exports = { integrate, integrateNetworkProbe, integrateStartupTransportResolver, installPhoneFullscreen, installProxyAuthentication, phoneWindowMode, termuxRuntimePaths, termuxProjectParams: termuxRequestParams, termuxRequestParams, termuxEnvironmentInstructions, readConfig, manifest, copyArchive, validate, officialUrl };
