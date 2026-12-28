"""Apply one fingerprint-gated dependency-provider hook to a known client ASAR.

The original archive is preserved. Only reviewed modules receive added
Codex adapters; every existing byte in every other member is retained. This is
a Codex client integration, never represented as an unchanged official ASAR.
"""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import tempfile

KNOWN = {'d6511a6999ba4a6e3579001274fc79addae3b2604503af52600523b4ccf3c9d3': {'module': '.vite/build/early-bootstrap-824-71d2a741f6138352.js',
                                                                      'sha256': 'be1ce76c13ab45bd2df4575e566a3cd8e8ff2315431a1e55d1ca398058d3b147',
                                                                      'insertions': [{'at': 244835,
                                                                                      'code': '\n'
                                                                                              ';/* Codex '
                                                                                              'workspace '
                                                                                              'provider v1 '
                                                                                              '*/\n'
                                                                                              "({resolveManifest:et,validatePaths:ew,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ew,diagnose:X}));\n",
                                                                                      'role': 'workspaceProvider'},
                                                                                     {'at': 227292,
                                                                                      'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                                                                                      'role': 'wrap-instructions-start'},
                                                                                     {'at': 227894,
                                                                                      'code': '}).instructions',
                                                                                      'role': 'wrap-instructions-end'},
                                                                                     {'at': 232768,
                                                                                      'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                                                                                      'role': 'wrap-downloadFile-start'},
                                                                                     {'at': 233509,
                                                                                      'code': '}).downloadFile',
                                                                                      'role': 'wrap-downloadFile-end'}]},
 'ff2f15086473082610eb5756177a4a7f926a05d715437070b84c4fca9b94dd85': {'module': '.vite/build/early-bootstrap-824-8c6252e0131a7fe3.js',
                                                                      'sha256': '135ba428856dcfa52b53be2cc714bef8ed4fe8cefdad6011e61c89f27069b36b',
                                                                      'insertions': [{'at': 244092,
                                                                                      'code': '\n'
                                                                                              ';/* Codex '
                                                                                              'workspace '
                                                                                              'provider v1 '
                                                                                              '*/\n'
                                                                                              "({resolveManifest:et,validatePaths:ew,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ew,diagnose:X}));\n",
                                                                                      'role': 'workspaceProvider'},
                                                                                     {'at': 226576,
                                                                                      'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                                                                                      'role': 'wrap-instructions-start'},
                                                                                     {'at': 227178,
                                                                                      'code': '}).instructions',
                                                                                      'role': 'wrap-instructions-end'},
                                                                                     {'at': 232039,
                                                                                      'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                                                                                      'role': 'wrap-downloadFile-start'},
                                                                                     {'at': 232752,
                                                                                      'code': '}).downloadFile',
                                                                                      'role': 'wrap-downloadFile-end'}]},
 '7dede49e4423c003f2133a89dd5de99e2ae03a4b0507f94c6a35c999f80e7c74': {'module': '.vite/build/application-network-startup-Bu9OoKJq.js',
                                                                      'sha256': 'cb1550aa4ea151512454654511f42844779cf53ef0300068034bec744cf91487',
                                                                      'names': ['Xr',
                                                                                'li',
                                                                                'Ei',
                                                                                'Hr',
                                                                                'zr']},
 'a39fb89a6a676d2ad0b47ce5b50d513a8024993403f5d2f5f99355d9c1b07179': {'module': '.vite/build/application-network-startup-BG13czUt.js',
                                                                      'sha256': '90db83017c05bf247b53a09bb04a3312e0003259c56144535b09805085b16a6c',
                                                                      'names': ['ea',
                                                                                'pa',
                                                                                'Aa',
                                                                                'Ki',
                                                                                'Ui']},
 '1306be560e77fbfb68dd8b0bccac58d52396a3d445f12810a50438fb05f2e61d': {'module': '.vite/build/src-VqXTPopo.js',
                                                                      'sha256': '8d056524ea3f5714e5e0a254afd88f018d58465bc6ea026adee3c80ff7799e29',
                                                                      'names': ['xB',
                                                                                'PB',
                                                                                'QB',
                                                                                'hB',
                                                                                'fB']}}


KNOWN['f0752b2e81b94fdfdd986091c80466a05cb2f848289fd4c20887cd411a577670'] = {'module': '.vite/build/early-bootstrap-824-fc5a1a4b8b4c6ac3.js',
 'sha256': 'c8aefdffe99868691304d228a789fccc836699784987fc8bcf95bd96ea6fba20',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': '6a19597cbc17c1c237e3c524e1a4585970f4395bd73c1383ae5bc99090f547dc'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-34c79998699157a6.js',
                'sha256': '943136e6b9f72336df43638a5b9ee6516c351ed1b9be734bd08bdc7452895a25',
                'at': 3213165},
 'catalogSync': {'module': 'webview/assets/async/191628.72f208c924.js',
                 'sha256': '775f0ef59fb0b9866f98ad6148c731548f9c5cd8c7ad2d6c60b40ef83d03639f',
                 'at': 132147,
                 'before': ',(0,u.useEffect)(()=>{r?.then(()=>f.reconcileHosts()).catch(()=>{})},[r,f])',
                 'code': ',(0,u.useEffect)(()=>{f.updateStatus(n)},[f,n])'},
 'insertions': [{'at': 241217,
                 'code': '\n'
                         ';/* Codex workspace provider v1 */\n'
                         "({resolveManifest:et,validatePaths:ev,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ev,diagnose:X}));\n",
                 'role': 'workspaceProvider'},
                {'at': 222741,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 223343, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 228232,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 228973, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}]}

# Official Linux ARM64 desktop 26.1120.41243; same reviewed hook roles as 26.1117.31558.
KNOWN['d30bfa984959784848c051d443eae8b986ea2b7f46ec50bfbcdf5b6267fc36de'] = {'module': '.vite/build/early-bootstrap-824-2ecd0bf923d56c72.js',
 'sha256': '6e21a71b8a2e0cff3fd7b45c0274e796b85432e30e9744525030162fa640b34e',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': '07cfc0e1966e19e0344206402e0f4fa7a73e938e535d097c5148521d8f00228e'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-5cf181a62de3d3c8.js',
                'sha256': '5cc6e031c038e97aee2e8b84f0be3658664387ba26218d2a3eefba46217278d8',
                'at': 2564918},
 'catalogSync': {'module': 'webview/assets/async/886197.66245499ac.js',
                 'sha256': '720143e45fd97e9944d89bb8a5692b3f7a0425692add2dce819e80a28143f16f',
                 'at': 132347,
                 'before': ',(0,h.useEffect)(()=>{a?.then(()=>g.reconcileHosts()).catch(()=>{})},[a,g])',
                 'code': ',(0,h.useEffect)(()=>{g.updateStatus(n)},[g,n])'},
 'insertions': [{'at': 241507,
                 'code': '\n'
                         ';/* Codex workspace provider v1 */\n'
                         "({resolveManifest:et,validatePaths:ev,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ev,diagnose:X}));\n",
                 'role': 'workspaceProvider'},
                {'at': 223031,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 223633, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 228522,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 229263, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}]}


# Linux ARM64 desktop 26.1123.91003 ships its reviewed webview in a sibling archive.
KNOWN['3f48f9577d715b25a6ee1d08ef67774c97df544fb8e210ef79f5b576bf165696'] = {'module': '.vite/build/early-bootstrap-824-eaeb72d036c94661.js',
 'sha256': 'b9ec2081ab134e3697021d96b23415385f8028e0826b4f03d50a81d563aeb5e7',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': 'c02e98c8ec992d3922462438d36357350a858b59acf8e7d85fad2a4f903e083c'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-2db3a1aa932649b6.js',
                'at': 2587607,
                'sha256': '6d8bbb2c3483656af77275de2db3bec47fad93ee4345545ac3ad85379b03ddc7'},
 'webview': {'sha256': '41f70f3d7082af358ec341f0357409459db04402c052bed7b0a0bcb9345d579b'},
 'insertions': [{'at': 241569,
                 'code': '\n'
                         ';/* Codex workspace provider v1 */\n'
                         "({resolveManifest:et,validatePaths:ev,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ev,diagnose:X}));\n",
                 'role': 'workspaceProvider'},
                {'at': 223093,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 223695, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 228584,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 229325, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}]}

KNOWN['41f70f3d7082af358ec341f0357409459db04402c052bed7b0a0bcb9345d579b'] = {'module': 'webview/assets/async/204584.a79819305f.js',
 'sha256': '9085d5bec9362a37fea882a4a64b1b5ef30df134b24f59713e2b0a1bb9eed3ed',
 'catalogOnly': True,
 'catalogSync': {'module': 'webview/assets/async/204584.a79819305f.js',
                 'sha256': '9085d5bec9362a37fea882a4a64b1b5ef30df134b24f59713e2b0a1bb9eed3ed',
                 'at': 131247,
                 'before': ',(0,h.useEffect)(()=>{a?.then(()=>g.reconcileHosts()).catch(()=>{})},[a,g])',
                 'code': ',(0,h.useEffect)(()=>{g.updateStatus(n)},[g,n])'}}


# Official Linux ARM64 desktop 26.1123.101703; provider and window-mode bodies unchanged.
KNOWN['38150d8f707116dbdd193e0235d468d8c42b566931be32cd4d6770308904bf16'] = {'module': '.vite/build/early-bootstrap-824-eaeb72d036c94661.js',
 'sha256': 'b9ec2081ab134e3697021d96b23415385f8028e0826b4f03d50a81d563aeb5e7',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': '7522e094680a8175dd2c6c76147431916b05a11eaa69a5aee55ee8d3b2b52e49'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-a10132c76362bf99.js',
                'sha256': '8cf69aecc1b09a8796ae3608ae5843594b2cce7bf2e3a9682527273f20774520',
                'at': 2587861},
 'webview': {'sha256': '7ac4b2140b75b73e8cd573bd058e244098099cf3c1e78d1a534dcf00ae8a4b60'},
 'insertions': [{'at': 241569,
                 'code': '\n'
                         ';/* Codex workspace provider v1 */\n'
                         "({resolveManifest:et,validatePaths:ev,diagnose:X}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:et,validatePaths:ev,diagnose:X}));\n",
                 'role': 'workspaceProvider'},
                {'at': 223093,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 223695, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 228584,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 229325, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}]}

KNOWN['7ac4b2140b75b73e8cd573bd058e244098099cf3c1e78d1a534dcf00ae8a4b60'] = {'module': 'webview/assets/async/284189.39adf92c76.js',
 'sha256': '5cc4a9e2c30190470a49b5f7ada84ac49ccd1c6066317848ba29fb797bb9af37',
 'catalogOnly': True,
 'catalogSync': {'module': 'webview/assets/async/284189.39adf92c76.js',
                 'sha256': '5cc4a9e2c30190470a49b5f7ada84ac49ccd1c6066317848ba29fb797bb9af37',
                 'at': 131412,
                 'before': ',(0,h.useEffect)(()=>{a?.then(()=>g.reconcileHosts()).catch(()=>{})},[a,g])',
                 'code': ',(0,h.useEffect)(()=>{g.updateStatus(n)},[g,n])'}}



# Reviewed running-summary schema compatibility for the current desktop pair.
KNOWN['7ac4b2140b75b73e8cd573bd058e244098099cf3c1e78d1a534dcf00ae8a4b60']['runningSummary'] = [{'module': 'webview/assets/async/400187.31a2f0e760.js', 'sha256': 'cac4d17d9a96867fde10e0ef33410ff98d71c468bbef6c9efce26683d5df80a9', 'replacements': [{'before': 'past:null==n?t:`${t} ${n}`})).pipe(s),l=r.KCZ([o,s])', 'after': 'past:null==n?t:`${t} ${n}`})).pipe(s),l=r.KCZ([o,s,r.Ikc({labels:r.PVZ([a])}).transform(({labels:[e]})=>({summary:e,past:e})).pipe(s),i.T2.transform(({summary:e})=>({summary:e,past:e}))])'}, {'before': 'minItems:2,maxItems:3}},required:["labels"]', 'after': 'minItems:1,maxItems:3}},required:["labels"]'}, {'before': 'Use labels like ["Checking","Checked","checkout totals"], or two complete headings when they share no subject.', 'after': 'Use one short heading, or labels like ["Checking","Checked","checkout totals"] for paired active and completed headings.'}]}, {'module': 'webview/assets/async/337991.769b9ee7ca.js', 'sha256': '7bfeec515fbe39fab6b31f9b5fe054c9df6a2b598a034bfd0a0d1fd93ac1d5be', 'replacements': [{'before': 'r&&d.U.safeParse(tB.arguments).success||t&&v.T2.safeParse(tB.arguments).success', 'after': 'd.U.safeParse(tB.arguments).success||v.T2.safeParse(tB.arguments).success'}]}]


KNOWN['38150d8f707116dbdd193e0235d468d8c42b566931be32cd4d6770308904bf16']['termuxRuntime'] = [
    {'module': '.vite/build/early-bootstrap-916-a10132c76362bf99.js',
     'sha256': '8cf69aecc1b09a8796ae3608ae5843594b2cce7bf2e3a9682527273f20774520',
     'before': 'return{codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,ty.aGC)(c),nodePath:p.path,nodePathSource:p.source,nodeReplPath:m.path,nodeReplPathSource:m.source,platform:r}',
     'after': "return require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,ty.aGC)(c),nodePath:p.path,nodePathSource:p.source,nodeReplPath:m.path,nodeReplPathSource:m.source,platform:r},e)"},
    {'module': '.vite/build/app-server-host.js',
     'sha256': 'f345c5b24bf9dc71d5ea9b2a0a515c2dc8ba19133e4bb76e2a8f2618dfdfe691',
     'before': 'return{codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,SE.aG)(u),nodePath:p.path,nodePathSource:p.source,nodeReplPath:f.path,nodeReplPathSource:f.source,platform:r}',
     'after': "return require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,SE.aG)(u),nodePath:p.path,nodePathSource:p.source,nodeReplPath:f.path,nodeReplPathSource:f.source,platform:r},e)"}
]

# Local frontend request preparation, before the byte-stream CLI transport.
KNOWN['38150d8f707116dbdd193e0235d468d8c42b566931be32cd4d6770308904bf16']['termuxProjectPaths'] = [{
    'module': '.vite/build/app-server-host.js',
    'sha256': 'f345c5b24bf9dc71d5ea9b2a0a515c2dc8ba19133e4bb76e2a8f2618dfdfe691',
    'before': 'Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:t}))',
    'after': "Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxProjectParams(e.method,t,n.hostConfig)}))"
}]


# Official signed Linux ARM64 client 26.1204.51411. Local mobile UI and terminal call sites.
KNOWN['a8794b4f6049520becdf30599324c1a81e84085460033b932893627e25e36c6f'] = {'module': '.vite/build/early-bootstrap-687-ddad4834f4e5cc87.js',
 'sha256': '3514c1efcaf96af786ed179365f57d804c7c5310b6f49086cd972878ac27b5c6',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': 'd3038e106ece4a61fe00a1aa95d3e869ff63dc6f631d943a7f290be75ac07a8a'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-e17b53b8d0d9c1f6.js',
                'sha256': 'fa72075b5c7f98afb10f564fa67e7ca0906b8a8ef49a7d083bf4f25ea0949c31',
                'at': 2629445},
 'webview': {'sha256': '741266fc269f9cf16c2f0857b4febea016a69c3d88da740292fc449b527daaad'},
 'insertions': [{'at': 246862,
                 'code': ";({resolveManifest:ea,validatePaths:eO,diagnose:et}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:ea,validatePaths:eO,diagnose:et}));",
                 'role': 'workspaceProvider'},
                {'at': 226947,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 227549, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 232901,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 232936, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}],
 'termuxRuntime': [{'module': '.vite/build/early-bootstrap-916-e17b53b8d0d9c1f6.js',
                    'sha256': 'fa72075b5c7f98afb10f564fa67e7ca0906b8a8ef49a7d083bf4f25ea0949c31',
                    'before': 'return{codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,tv.aGC)(c),nodePath:p.path,nodePathSource:p.source,nodeReplPath:g.path,nodeReplPathSource:g.source,platform:r}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,tv.aGC)(c),nodePath:p.path,nodePathSource:p.source,nodeReplPath:g.path,nodeReplPathSource:g.source,platform:r},e)"},
                   {'module': '.vite/build/app-server-host.js',
                    'sha256': 'edef7a8ae9ce1d86fab85a73565fe225bb3d37dd1341e74e29a102b7295dcf66',
                    'before': 'return{codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,_Q.aG)(u),nodePath:p.path,nodePathSource:p.source,nodeReplPath:f.path,nodeReplPathSource:f.source,platform:r}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:h.path,codexCliPathSource:h.source,nodeModuleDirs:(0,_Q.aG)(u),nodePath:p.path,nodePathSource:p.source,nodeReplPath:f.path,nodeReplPathSource:f.source,platform:r},e)"}],
 'termuxProjectPaths': [{'module': '.vite/build/app-server-host.js',
                         'sha256': 'edef7a8ae9ce1d86fab85a73565fe225bb3d37dd1341e74e29a102b7295dcf66',
                         'before': 'Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:t}))',
                         'after': "Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxProjectParams(e.method,t,n.hostConfig)}))"}],
 'androidDesktop': [{'module': '.vite/build/early-bootstrap-916-e17b53b8d0d9c1f6.js',
                     'sha256': 'fa72075b5c7f98afb10f564fa67e7ca0906b8a8ef49a7d083bf4f25ea0949c31',
                     'replacements': [{'role': 'project-directory',
                                       'before': 'null==i?await th.dialog.showOpenDialog(n):await '
                                                 'th.dialog.showOpenDialog(i,n)',
                                       'after': 'process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('project',i,n.defaultPath):null==i?await "
                                                'th.dialog.showOpenDialog(n):await th.dialog.showOpenDialog(i,n)'},
                                      {'role': 'mixed-folder-markers',
                                       'before': 'null==n&&t&&!r&&null==e&&"darwin"===process.platform',
                                       'after': 'null==n&&t&&!r&&null==e&&("darwin"===process.platform||!!process.env.CODEX_PICKER_DIR)'},
                                      {'role': 'chat-references',
                                       'before': 'null==d?await th.dialog.showOpenDialog(c):await '
                                                 'th.dialog.showOpenDialog(d,c)',
                                       'after': 'null==n&&t&&!r&&null==e&&process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('refs',d,c.defaultPath):null==d?await "
                                                'th.dialog.showOpenDialog(c):await th.dialog.showOpenDialog(d,c)'},
                                      {'role': 'local-integrated-terminal',
                                       'before': 'backend:Je.create({command:null==n?r:',
                                       'after': 'backend:Je.create({command:"1"===process.env.CODEX_TERMUX?["/usr/local/bin/codex-terminal"]:null==n?r:'}]}]}
KNOWN['741266fc269f9cf16c2f0857b4febea016a69c3d88da740292fc449b527daaad'] = {'module': 'webview/assets/async/949260.31c774d0b4.js',
 'sha256': '8b1d39aafe3e846d6c53ef1d717bac8f929d56e711e3d758b832aad02c75597c',
 'catalogOnly': True,
 'catalogSync': {'module': 'webview/assets/async/949260.31c774d0b4.js',
                 'sha256': '8b1d39aafe3e846d6c53ef1d717bac8f929d56e711e3d758b832aad02c75597c',
                 'at': 252195,
                 'before': ',(0,p.useEffect)(()=>{a?.then(()=>y.reconcileHosts()).catch(()=>{})},[a,y])',
                 'code': ',(0,p.useEffect)(()=>{y.updateStatus(n)},[y,n])'},
 'runningSummary': [{'module': 'webview/assets/async/952782.fa786babb8.js',
                     'sha256': 'f75a589fbdb6a64aa01b28e9176487270bcf526a5b9e6868751fc7b12dfcfc60',
                     'replacements': [{'before': 'past:null==n?t:`${t} ${n}`})).pipe(s),l=r.KCZ([o,s])',
                                       'after': 'past:null==n?t:`${t} '
                                                '${n}`})).pipe(s),l=r.KCZ([o,s,r.Ikc({labels:r.PVZ([a])}).transform(({labels:[e]})=>({summary:e,past:e})).pipe(s),i.T2.transform(({summary:e})=>({summary:e,past:e}))])'},
                                      {'before': 'minItems:2,maxItems:3}},required:["labels"]',
                                       'after': 'minItems:1,maxItems:3}},required:["labels"]'},
                                      {'before': 'Use labels like ["Checking","Checked","checkout totals"], or two complete '
                                                 'headings when they share no subject.',
                                       'after': 'Use one short heading, or labels like ["Checking","Checked","checkout '
                                                'totals"] for paired active and completed headings.'}]},
                    {'module': 'webview/assets/async/402554.aa14975590.js',
                     'sha256': 'ff1a222b050e8d958480733929e8a377459092eac63cf6c0a092ab813f9f0bc6',
                     'replacements': [{'before': 'r&&u.U.safeParse(tU.arguments).success||t&&y.T2.safeParse(tU.arguments).success',
                                       'after': 'u.U.safeParse(tU.arguments).success||y.T2.safeParse(tU.arguments).success'}]}]}


# Official signed Linux ARM64 client 26.1209.22210. Local mobile UI and terminal call sites.
KNOWN['6f78cda914ecf7095587e3be1abc478b21252f578d4e78425673ed2bfda86a67'] = {'module': '.vite/build/early-bootstrap-687-1d5870d85be30950.js',
 'sha256': '5c29f6a9e85528fb15827679a801b56a22a708d65f11fb83c33a8ff901e0603a',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': 'a5c073c318b1ea54889e779e4da28ae0a13f63860e928474a6afe4b8445ce70c'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-acea3364d7c16253.js',
                'sha256': 'ee1d6665409d6b1e7610be049202b9fd22ae5dad17b806b877c307fa71035c0e',
                'at': 2675031,
                'before': 'let n="onboarding"!==t.mode?null:'},
 'webview': {'sha256': '1ef627ecd7080bb367bc83edd5d874430c508c4d20b1983a599d4dff6b7e3723'},
 'insertions': [{'at': 250249,
                 'code': ";({resolveManifest:ec,validatePaths:eR,diagnose:es}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:ec,validatePaths:eR,diagnose:es}));",
                 'role': 'workspaceProvider'},
                {'at': 230925,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 231527, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 236880,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 236915, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}],
 'termuxRuntime': [{'module': '.vite/build/early-bootstrap-916-acea3364d7c16253.js',
                    'sha256': 'ee1d6665409d6b1e7610be049202b9fd22ae5dad17b806b877c307fa71035c0e',
                    'before': 'return{codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,tv.aGC)(r),nodePath:a.path,nodePathSource:a.source,nodeReplPath:o.path,nodeReplPathSource:o.source,platform:t}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,tv.aGC)(r),nodePath:a.path,nodePathSource:a.source,nodeReplPath:o.path,nodeReplPathSource:o.source,platform:t},e)"},
                   {'module': '.vite/build/app-server-host.js',
                    'sha256': 'd1114bb5a89ba9057495d3f1716bb000411356896605817639fcb8f2f72296a1',
                    'before': 'return{codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,V.aG)(r),nodePath:o.path,nodePathSource:o.source,nodeReplPath:a.path,nodeReplPathSource:a.source,platform:t}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,V.aG)(r),nodePath:o.path,nodePathSource:o.source,nodeReplPath:a.path,nodeReplPathSource:a.source,platform:t},e)"}],
 'termuxProjectPaths': [{'module': '.vite/build/app-server-host.js',
                         'sha256': 'd1114bb5a89ba9057495d3f1716bb000411356896605817639fcb8f2f72296a1',
                         'before': 'Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:t}))',
                         'after': "Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxProjectParams(e.method,t,n.hostConfig)}))"}],
 'androidDesktop': [{'module': '.vite/build/early-bootstrap-916-acea3364d7c16253.js',
                     'sha256': 'ee1d6665409d6b1e7610be049202b9fd22ae5dad17b806b877c307fa71035c0e',
                     'replacements': [{'role': 'project-directory',
                                       'before': 'null==n?await th.dialog.showOpenDialog(i):await '
                                                 'th.dialog.showOpenDialog(n,i)',
                                       'after': 'process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('project',n,i.defaultPath):null==n?await "
                                                'th.dialog.showOpenDialog(i):await th.dialog.showOpenDialog(n,i)'},
                                      {'role': 'mixed-folder-markers',
                                       'before': 'null==i&&t&&!r&&null==e&&"darwin"===process.platform',
                                       'after': 'null==i&&t&&!r&&null==e&&("darwin"===process.platform||!!process.env.CODEX_PICKER_DIR)'},
                                      {'role': 'chat-references',
                                       'before': 'null==d?await th.dialog.showOpenDialog(c):await '
                                                 'th.dialog.showOpenDialog(d,c)',
                                       'after': 'null==i&&t&&!r&&null==e&&process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('refs',d,c.defaultPath):null==d?await "
                                                'th.dialog.showOpenDialog(c):await th.dialog.showOpenDialog(d,c)'},
                                      {'role': 'local-integrated-terminal',
                                       'before': 'backend:ZB.create({command:null==i?r:',
                                       'after': 'backend:ZB.create({command:"1"===process.env.CODEX_TERMUX?["/usr/local/bin/codex-terminal"]:null==i?r:'}]}]}
# This client unmounts the navigation tree after each close. Keep the existing
# panel (memo slot 187) only while the navigation children (179) are identical.
# The upstream width/animation still runs. Once closed, the retained aside is
# inert and invisible. Never pre-mount a panel or retain a different page's slot.
KNOWN['1ef627ecd7080bb367bc83edd5d874430c508c4d20b1983a599d4dff6b7e3723'] = {'module': 'webview/assets/async/925098.c1572e76a5.js',
 'sha256': '3924a452df3a909b02111db51ae5d29c59ee1ba8850fc83481d929a5253123f2',
 'catalogOnly': True,
 'catalogSync': {'module': 'webview/assets/async/925098.c1572e76a5.js',
                 'sha256': '3924a452df3a909b02111db51ae5d29c59ee1ba8850fc83481d929a5253123f2',
                 'at': 226033,
                 'before': ',(0,h.useEffect)(()=>{i?.then(()=>y.reconcileHosts()).catch(()=>{})},[i,y])',
                 'code': ',(0,h.useEffect)(()=>{y.updateStatus(n)},[y,n])'},
 'runningSummary': [{'module': 'webview/assets/async/448563.5012a60e1f.js',
                     'sha256': '354c648c9aa1ba58d9c3d680be7b182c5e30207cfbccb9317d815647dc596ec6',
                     'replacements': [{'before': 'past:null==n?t:`${t} ${n}`})).pipe(s),l=r.KCZ([o,s])',
                                       'after': 'past:null==n?t:`${t} '
                                                '${n}`})).pipe(s),l=r.KCZ([o,s,r.Ikc({labels:r.PVZ([a])}).transform(({labels:[e]})=>({summary:e,past:e})).pipe(s),i.T2.transform(({summary:e})=>({summary:e,past:e}))])'},
                                      {'before': 'minItems:2,maxItems:3}},required:["labels"]',
                                       'after': 'minItems:1,maxItems:3}},required:["labels"]'},
                                      {'before': 'When the tool takes labels, pass two complete headings',
                                       'after': 'When the tool takes labels, pass one short heading, two complete '
                                                'headings'}]}],
 'androidDesktop': [{'module': 'webview/assets/async/925098.c1572e76a5.js',
                     'sha256': '3924a452df3a909b02111db51ae5d29c59ee1ba8850fc83481d929a5253123f2',
                     'replacements': [{'role': 'navigation-slot',
                                       'before': 's=q?{appearance:T||P&&!O?',
                                       'after': 's=q?{androidNavigation:!0,appearance:T||P&&!O?'},
                                      {'role': 'reuse-mounted-navigation',
                                       'before': 'ey=e7&&(!tY||tn)&&(t_||t$||e$)&&(0,r.jsx)(tq,{framed:tr',
                                       'after': 'ey=e7&&(!tY||tn)&&(t_||t$||e$||eM?.androidNavigation&&eO[187]?.type===tq&&eO[179]===eJ)&&(0,r.jsx)(tq,{androidParked:!(t_||t$||e$),framed:tr'},
                                      {'role': 'hide-inactive-navigation',
                                       'before': 'I=_[58],I}function tG(e)',
                                       'after': 'I=_[58],e.androidParked?(0,d.cloneElement)(I,{inert:!0,"aria-hidden":!0,style:{...y,visibility:"hidden",pointerEvents:"none"}}):I}function '
                                                'tG(e)'}]}]}

# Overlay only the reviewed navigation slot. Keep the shipped androidDesktop
# recipe above byte-for-byte so archives adapted by 1.0.0.6 remain admissible.
# The shell's existing overlay-width branch keeps content measurements stable;
# the animated width lives only on the aside's compositor transform.
# Keep tY false: its separate browser-responsive path hides the real Activity,
# and was disabled in the original client too. The overlay uses the real tree.
KNOWN['1ef627ecd7080bb367bc83edd5d874430c508c4d20b1983a599d4dff6b7e3723']['phoneSidebar'] = [{
    'module': 'webview/assets/async/925098.c1572e76a5.js',
    'sha256': '3924a452df3a909b02111db51ae5d29c59ee1ba8850fc83481d929a5253123f2',
    'replacements': [
        {'role': 'chat-only-navigation',
         # yH shares this slot with settings. The compiler memoizes the slot
         # without pathname, so invalidate on mode changes (not every thread).
         'before': 'q=U&&null==M&&(O||!0),G=',
         'after': 'q=U&&null==M&&(O||!0),androidChat=null==S&&("/"===C.pathname||null!=(0,u.B6)("/local/:conversationId",C.pathname)),G='},
        # A collapsed rail still paints its measured width. Leave these slots
        # in normal flow so the workspace and the rail never share that space.
        {'role': 'chat-only-reserve-rail',
         'before': 'androidChat=null==S&&',
         'after': 'androidChat=!P&&!T&&null==S&&'},
        {'role': 'chat-only-slot-cache',
         'before': 'x[14]!==j?(s=q?{androidNavigation:!0,appearance:',
         'after': 'x[14]!==j||q&&x[15]?.androidNavigation!==androidChat?(s=q?{androidNavigation:androidChat,appearance:'},
        {'role': 'navigation-overlay-width',
         'before': 't$=e7&&tB,tX=!1,tY=eB&&tX',
         'after': 't$=e7&&tB,tX=!!eM?.androidNavigation,tY=!1'},
        {'role': 'constant-root-navigation-width',
         'before': 'nx=eB?void 0:t3',
         'after': 'nx=eM?.androidNavigation?"0px":eB?void 0:t3'},
        {'role': 'stationary-content-backing',
         'before': 'n_=null!=eM&&null==e1&&tI;',
         'after': 'n_=null!=eM&&null==e1&&tI&&!eM?.androidNavigation;'},
        {'role': 'retain-real-sidebar-open-state',
         'before': 'nC=tt?n_:ty;',
         'after': 'nC=eM?.androidNavigation?ty:tt?n_:ty;'},
        {'role': 'full-width-workspace-target',
         'before': 'workspaceTargetWidth:tI?np:nh',
         'after': 'workspaceTargetWidth:eM?.androidNavigation?nu:tI?np:nh'},
        {'role': 'navigation-overlay-panel',
         'before': 'tq,{androidParked:!(t_||t$||e$),framed:tr',
         'after': 'tq,{androidOverlay:!!eM?.androidNavigation,androidParked:!(t_||t$||e$),framed:tr'},
        {'role': 'panel-local-slide',
         'before': 'let ee=(0,D.G)(h),et=(0,D.G)(ee,tG),en=',
         'after': 'let ee=(0,D.G)(h),et=(0,D.G)(ee,tG),androidSlide=(0,D.G)([B,ee],e=>(e[0]-e[1])*("rtl"===$?-1:1)),en='},
        {'role': 'overlay-transform-and-parked-state',
         'before': 'I=_[58],e.androidParked?(0,d.cloneElement)(I,{inert:!0,"aria-hidden":!0,style:{...y,visibility:"hidden",pointerEvents:"none"}}):I}function tG(e)',
         'after': 'I=_[58],e.androidOverlay||e.androidParked?(0,d.cloneElement)(I,{...(e.androidParked?{inert:!0,"aria-hidden":!0}:{}),style:{...(e.androidOverlay?{width:et,position:"absolute",insetBlock:0,insetInlineStart:0,zIndex:41,backgroundColor:"var(--color-surface)",x:androidSlide}:y),...(e.androidParked?{visibility:"hidden",pointerEvents:"none"}:{})}}):I}function tG(e)'},
    ],
}]


# Official signed Linux ARM64 client 26.1209.41427. Local mobile UI and terminal call sites.
KNOWN['50311be07a8acb64d398f860854641871a9581c2ecfd03d8c0ac63d3b87b2650'] = {'module': '.vite/build/early-bootstrap-687-1d5870d85be30950.js',
 'sha256': '5c29f6a9e85528fb15827679a801b56a22a708d65f11fb83c33a8ff901e0603a',
 'bootstrap': {'module': '.vite/build/early-bootstrap.js',
               'sha256': 'f219bb44d02dd9335bf58a7a5bf6d368768aa54007b571426bd27d5eb6106263'},
 'windowMode': {'module': '.vite/build/early-bootstrap-916-d7f9461fabeceed4.js',
                'sha256': '4b5e948e7dd271d5968d96144a04c33656d188c99b59a53f1ef81a34304632fd',
                'at': 2675675,
                'before': 'let n="onboarding"!==t.mode?null:'},
 'webview': {'sha256': '504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad'},
 'insertions': [{'at': 250249,
                 'code': ";({resolveManifest:ec,validatePaths:eR,diagnose:es}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({resolveManifest:ec,validatePaths:eR,diagnose:es}));",
                 'role': 'workspaceProvider'},
                {'at': 230925,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({instructions:",
                 'role': 'wrap-instructions-start'},
                {'at': 231527, 'code': '}).instructions', 'role': 'wrap-instructions-end'},
                {'at': 236880,
                 'code': "require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({downloadFile:",
                 'role': 'wrap-downloadFile-start'},
                {'at': 236915, 'code': '}).downloadFile', 'role': 'wrap-downloadFile-end'}],
 'termuxRuntime': [{'module': '.vite/build/early-bootstrap-916-d7f9461fabeceed4.js',
                    'sha256': '4b5e948e7dd271d5968d96144a04c33656d188c99b59a53f1ef81a34304632fd',
                    'before': 'return{codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,tv.aGC)(r),nodePath:a.path,nodePathSource:a.source,nodeReplPath:o.path,nodeReplPathSource:o.source,platform:t}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,tv.aGC)(r),nodePath:a.path,nodePathSource:a.source,nodeReplPath:o.path,nodeReplPathSource:o.source,platform:t},e)"},
                   {'module': '.vite/build/app-server-host.js',
                    'sha256': '29134055e750bdd80ff50e9b49bb4ce7c55c7593a756e075c9e9517a72314727',
                    'before': 'return{codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,V.aG)(r),nodePath:o.path,nodePathSource:o.source,nodeReplPath:a.path,nodeReplPathSource:a.source,platform:t}',
                    'after': 'return '
                             "require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxRuntimePaths({codexCliPath:s.path,codexCliPathSource:s.source,nodeModuleDirs:(0,V.aG)(r),nodePath:o.path,nodePathSource:o.source,nodeReplPath:a.path,nodeReplPathSource:a.source,platform:t},e)"}],
 'termuxProjectPaths': [{'module': '.vite/build/app-server-host.js',
                         'sha256': '29134055e750bdd80ff50e9b49bb4ce7c55c7593a756e075c9e9517a72314727',
                         'before': 'Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:t}))',
                         'after': "Promise.resolve(i.prepareRequest(e,t)).then(t=>({...e,params:require('/usr/local/lib/codex/codex-workspace-provider.cjs').termuxProjectParams(e.method,t,n.hostConfig)}))"}],
 'androidDesktop': [{'module': '.vite/build/early-bootstrap-916-d7f9461fabeceed4.js',
                     'sha256': '4b5e948e7dd271d5968d96144a04c33656d188c99b59a53f1ef81a34304632fd',
                     'replacements': [{'role': 'project-directory',
                                       'before': 'null==n?await th.dialog.showOpenDialog(i):await '
                                                 'th.dialog.showOpenDialog(n,i)',
                                       'after': 'process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('project',n,i.defaultPath):null==n?await "
                                                'th.dialog.showOpenDialog(i):await th.dialog.showOpenDialog(n,i)'},
                                      {'role': 'mixed-folder-markers',
                                       'before': 'null==i&&t&&!r&&null==e&&"darwin"===process.platform',
                                       'after': 'null==i&&t&&!r&&null==e&&("darwin"===process.platform||!!process.env.CODEX_PICKER_DIR)'},
                                      {'role': 'chat-references',
                                       'before': 'null==d?await th.dialog.showOpenDialog(c):await '
                                                 'th.dialog.showOpenDialog(d,c)',
                                       'after': 'null==i&&t&&!r&&null==e&&process.env.CODEX_PICKER_DIR?await '
                                                "require('/usr/local/lib/codex/codex-file-picker.cjs').pick('refs',d,c.defaultPath):null==d?await "
                                                'th.dialog.showOpenDialog(c):await th.dialog.showOpenDialog(d,c)'},
                                      {'role': 'local-integrated-terminal',
                                       'before': 'backend:ZW.create({command:null==i?r:',
                                       'after': 'backend:ZW.create({command:"1"===process.env.CODEX_TERMUX?["/usr/local/bin/codex-terminal"]:null==i?r:'}]}]}
# This client unmounts the navigation tree after each close. Keep the existing
# panel (memo slot 187) only while the navigation children (179) are identical.
# The upstream width/animation still runs. Once closed, the retained aside is
# inert and invisible. Never pre-mount a panel or retain a different page's slot.
KNOWN['504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad'] = {'module': 'webview/assets/async/925098.579bf446a9.js',
 'sha256': '851aa1b142a869ae2b81a4760cd6204ceba59836624ce4ce8d761036bde4f6b8',
 'catalogOnly': True,
 'catalogSync': {'module': 'webview/assets/async/925098.579bf446a9.js',
                 'sha256': '851aa1b142a869ae2b81a4760cd6204ceba59836624ce4ce8d761036bde4f6b8',
                 'at': 226047,
                 'before': ',(0,h.useEffect)(()=>{i?.then(()=>y.reconcileHosts()).catch(()=>{})},[i,y])',
                 'code': ',(0,h.useEffect)(()=>{y.updateStatus(n)},[y,n])'},
 'runningSummary': [{'module': 'webview/assets/async/448563.1b7af03fb0.js',
                     'sha256': 'cfe047b3609667235a5377ef40d16a5ec80d5b29a11f40eb3f5cccc9ac6fac0e',
                     'replacements': [{'before': 'past:null==n?t:`${t} ${n}`})).pipe(s),l=r.KCZ([o,s])',
                                       'after': 'past:null==n?t:`${t} '
                                                '${n}`})).pipe(s),l=r.KCZ([o,s,r.Ikc({labels:r.PVZ([a])}).transform(({labels:[e]})=>({summary:e,past:e})).pipe(s),i.T2.transform(({summary:e})=>({summary:e,past:e}))])'},
                                      {'before': 'minItems:2,maxItems:3}},required:["labels"]',
                                       'after': 'minItems:1,maxItems:3}},required:["labels"]'},
                                      {'before': 'When the tool takes labels, pass two complete headings',
                                       'after': 'When the tool takes labels, pass one short heading, two complete '
                                                'headings'}]}],
 'androidDesktop': [{'module': 'webview/assets/async/925098.579bf446a9.js',
                     'sha256': '851aa1b142a869ae2b81a4760cd6204ceba59836624ce4ce8d761036bde4f6b8',
                     'replacements': [{'role': 'navigation-slot',
                                       'before': 's=q?{appearance:T||P&&!O?',
                                       'after': 's=q?{androidNavigation:!0,appearance:T||P&&!O?'},
                                      {'role': 'reuse-mounted-navigation',
                                       'before': 'ey=e7&&(!tY||tn)&&(t_||t$||e$)&&(0,r.jsx)(tq,{framed:tr',
                                       'after': 'ey=e7&&(!tY||tn)&&(t_||t$||e$||eM?.androidNavigation&&eO[187]?.type===tq&&eO[179]===eJ)&&(0,r.jsx)(tq,{androidParked:!(t_||t$||e$),framed:tr'},
                                      {'role': 'hide-inactive-navigation',
                                       'before': 'I=_[58],I}function tG(e)',
                                       'after': 'I=_[58],e.androidParked?(0,d.cloneElement)(I,{inert:!0,"aria-hidden":!0,style:{...y,visibility:"hidden",pointerEvents:"none"}}):I}function '
                                                'tG(e)'}]}]}

KNOWN['504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad']['phoneSidebar'] = [{
    'module': KNOWN['504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad']['module'],
    'sha256': KNOWN['504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad']['sha256'],
    'replacements': KNOWN['1ef627ecd7080bb367bc83edd5d874430c508c4d20b1983a599d4dff6b7e3723']['phoneSidebar'][0]['replacements'],
}]
# X11 without a compositor cannot display transparent pet windows.
# Use the upstream disabled state for every copy of the lazy feature selector.
KNOWN['50311be07a8acb64d398f860854641871a9581c2ecfd03d8c0ac63d3b87b2650']['androidDesktop'][0]['replacements'].append({
    'role': 'disable-pet-restore',
    'before': 'restoreOverlay:async e=>{g(e.petsEnabled),m(e.onDemandEnabled),e.petsEnabled?x||(x=!0,await w(l)):x=!1}',
    'after': 'restoreOverlay:async()=>{g(!1),m(!1),x=!1}',
})
for _chunk, _hash in (
    ('289938.3fb8a86e08.js', '481160d9a3880dc1d7ba4905b2e73e5f58c24ccd8e4bf809d8cffe5699d5ec4d'),
    ('295225.58b5eba32b.js', 'a53e05ca3b1c2d7765aef4a5e50cd91a8d8034e43fc7ba1360a293633843b88e'),
    ('342763.b083563872.js', '25b9df02b426cbd3297adcde7ee90b646c3ab50c8c152cf6f0454a6ec19e57d5'),
    ('361692.d259e6be45.js', '9520dbd4fb85857d8d1eb1019a96024cf50ded6e523c3cc7107e989783e5bdfb'),
    ('408819.02957557fb.js', 'd6b9ceee1633b8132ad98cdbb5bdc9233184f869dcf5a7a105f76fc56ea43b27'),
    ('940934.3108c3793e.js', 'f0f533a45d742382dacafd0baa87edf994372c5acfe68908f51d403f8dd5dd39'),
):
    KNOWN['504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad']['androidDesktop'].append({
        'module': 'webview/assets/async/' + _chunk, 'sha256': _hash,
        'replacements': [{'role': 'hide-pets',
            'before': 'null==t||t.find(e=>"pets"===e.name)?.enabled===!1?"disabled":"enabled"',
            'after': '"disabled"'}],
    })


def digest(data):
    return hashlib.sha256(data).hexdigest()


def adapt(source):
    """Retain the in-memory API; installation uses the bounded stream plan."""
    stream = io.BytesIO(source)
    plan, descriptor = adaptation_plan(stream, digest(source))
    return b''.join(plan_chunks(stream, plan)), descriptor


def adaptation_plan(stream, source_sha256, *, bootstrap=True, catalog_sync=True, running_summary=True, termux_runtime=True, project_paths=True, phone_sidebar=True, chat_only=True, reserve_rail=True):
    descriptor = KNOWN.get(source_sha256)
    if descriptor is None:
        raise ValueError('Client revision not reviewed for the Codex workspace provider')
    stream.seek(0)
    _, header_size, payload_size, json_size = struct.unpack('<IIII', stream.read(16))
    if payload_size + 4 != header_size or json_size > payload_size - 4:
        raise ValueError('Unexpected ASAR header')
    base = 8 + header_size
    header = json.loads(stream.read(json_size))
    blocks = []
    offset = 0
    changed = []
    bootstrap_module = descriptor.get('bootstrap') if bootstrap else None
    window_mode = descriptor.get('windowMode') if bootstrap else None
    catalog_module = descriptor.get('catalogSync') if catalog_sync else None
    summary_modules = {item['module']: item for item in descriptor.get('runningSummary', ())} if running_summary else {}
    runtime_modules = {item['module']: item for item in descriptor.get('termuxRuntime', ())} if termux_runtime else {}
    project_modules = {item['module']: item for item in descriptor.get('termuxProjectPaths', ())} if project_paths else {}
    local_modules = {item['module']: item for item in descriptor.get('androidDesktop', ())}
    sidebar_modules = {item['module']: item for item in descriptor.get('phoneSidebar', ())} if phone_sidebar else {}

    def visit(directory, prefix=''):
        nonlocal offset
        for name, member in directory['files'].items():
            location = prefix + name
            if 'files' in member:
                visit(member, location + '/')
            elif 'offset' in member:
                start = base + int(member['offset'])
                size = member['size']
                segment = (start, size)
                if location == descriptor['module'] and not descriptor.get('catalogOnly'):
                    stream.seek(start)
                    data = stream.read(size)
                    if digest(data) != descriptor['sha256']:
                        raise ValueError('The dependency module differs from the reviewed bytes')
                    if 'insertions' in descriptor:
                        previous = len(data) + 1
                        for insertion in sorted(descriptor['insertions'], key=lambda item: item['at'], reverse=True):
                            at = insertion['at']
                            if type(at) is not int or not 0 <= at < previous:
                                raise ValueError('Invalid reviewed module insertion')
                            data = data[:at] + insertion['code'].encode('utf-8') + data[at:]
                            previous = at
                    else:
                        names = descriptor['names']
                        properties = ['resolveManifest', 'downloadFile', 'validatePaths', 'diagnose', 'instructions']
                        entries = ','.join(key + ':' + value for key, value in zip(properties, names))
                        hook = ("\n;/* Codex workspace provider v1 */\n"
                                f"({{{entries}}}=require('/usr/local/lib/codex/codex-workspace-provider.cjs').integrate({{{entries}}}));\n")
                        data += hook.encode()
                    segment = data
                    size = len(data)
                    changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                elif catalog_module and location == catalog_module['module']:
                    stream.seek(start)
                    data = stream.read(size)
                    if digest(data) != catalog_module['sha256']:
                        raise ValueError('The catalog module differs from the reviewed bytes')
                    at = catalog_module['at']
                    before = catalog_module['before'].encode('utf-8')
                    if data[at:at + len(before)] != before:
                        raise ValueError('The reviewed catalog status insertion differs')
                    # Keep the reader alive across status changes. Re-running
                    # its activation effect would dispose its paging caches.
                    data = data[:at] + catalog_module['code'].encode('utf-8') + data[at:]
                    segment = data
                    size = len(data)
                    changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                elif window_mode and location == window_mode['module']:
                    stream.seek(start)
                    data = stream.read(size)
                    if digest(data) != window_mode['sha256']:
                        raise ValueError('The window mode module differs from the reviewed bytes')
                    at = window_mode['at']
                    anchor = window_mode.get('before', 'let i="onboarding"!==t.mode?null:').encode()
                    if not data.startswith(anchor, at):
                        raise ValueError('The reviewed window mode insertion differs')
                    hook = b"t=require('/usr/local/lib/codex/codex-workspace-provider.cjs').phoneWindowMode(t);"
                    data = data[:at] + hook + data[at:]
                    segment = data
                    size = len(data)
                    changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                elif bootstrap_module and location == bootstrap_module['module']:
                    stream.seek(start)
                    data = stream.read(size)
                    if digest(data) != bootstrap_module['sha256']:
                        raise ValueError('The window bootstrap differs from the reviewed bytes')
                    # Register before the upstream bootstrap creates any windows,
                    # independently of lazy startup/configuration dependencies.
                    data = (b";/* Codex phone window bootstrap v1 */\n"
                            b";/* Codex phone window and proxy bootstrap v2 */\n"
                            b"require('/usr/local/lib/codex/codex-workspace-provider.cjs')"
                            b".installPhoneFullscreen(require('electron'));\n"
                            b"require('/usr/local/lib/codex/codex-workspace-provider.cjs')"
                            b".installProxyAuthentication(require('electron'));\n") + data
                    segment = data
                    size = len(data)
                    changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                elif location in summary_modules:
                    stream.seek(start)
                    data = stream.read(size)
                    summary = summary_modules[location]
                    if digest(data) != summary['sha256']:
                        raise ValueError('The running summary module differs from the reviewed bytes')
                    for replacement in summary['replacements']:
                        before = replacement['before'].encode('utf-8')
                        if data.count(before) != 1:
                            raise ValueError('The reviewed running summary anchor differs')
                        data = data.replace(before, replacement['after'].encode('utf-8'), 1)
                    segment, size = data, len(data)
                    changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                if location in runtime_modules:
                    runtime = runtime_modules[location]
                    stream.seek(start)
                    original = stream.read(member['size'])
                    if digest(original) != runtime['sha256']:
                        raise ValueError('The Termux runtime paths module differs from the reviewed bytes')
                    data = segment if isinstance(segment, bytes) else original
                    before = runtime['before'].encode()
                    if data.count(before) != 1:
                        raise ValueError('The reviewed Termux runtime paths anchor differs')
                    data = data.replace(before, runtime['after'].encode(), 1)
                    segment, size = data, len(data)
                    if location not in changed:
                        changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                if location in project_modules:
                    project = project_modules[location]
                    stream.seek(start)
                    original = stream.read(member['size'])
                    if digest(original) != project['sha256']:
                        raise ValueError('The Termux project paths module differs from the reviewed bytes')
                    data = segment if isinstance(segment, bytes) else original
                    before = project['before'].encode()
                    if data.count(before) != 1:
                        raise ValueError('The reviewed Termux project paths anchor differs')
                    data = data.replace(before, project['after'].encode(), 1)
                    segment, size = data, len(data)
                    if location not in changed:
                        changed.append(location)
                    if 'integrity' in member:
                        block_size = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),
                            blocks=[digest(data[i:i + block_size]) for i in range(0, len(data), block_size)])
                if location in local_modules:
                    config = local_modules[location]
                    stream.seek(start)
                    original = stream.read(member['size'])
                    if digest(original) != config['sha256']:
                        raise ValueError('Unexpected Android desktop module')
                    data = segment if isinstance(segment, bytes) else original
                    for anchor in config['replacements']:
                        before = anchor['before'].encode()
                        if data.count(before) != 1:
                            raise ValueError('Android desktop call site changed: '+anchor['role'])
                        data = data.replace(before, anchor['after'].encode(), 1)
                    segment, size = data, len(data)
                    if location not in changed: changed.append(location)
                    if 'integrity' in member:
                        b = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),blocks=[digest(data[i:i+b]) for i in range(0,size,b)])
                if location in sidebar_modules:
                    config = sidebar_modules[location]
                    stream.seek(start)
                    original = stream.read(member['size'])
                    if digest(original) != config['sha256']:
                        raise ValueError('Unexpected phone sidebar module')
                    data = segment if isinstance(segment, bytes) else original
                    for anchor in config['replacements']:
                        if not reserve_rail and anchor.get('role') == 'chat-only-reserve-rail':
                            continue
                        if not chat_only and anchor.get('role', '').startswith('chat-only-'):
                            continue
                        before = anchor['before'].encode()
                        if data.count(before) != 1:
                            raise ValueError('Phone sidebar call site changed: '+anchor['role'])
                        data = data.replace(before, anchor['after'].encode(), 1)
                    segment, size = data, len(data)
                    if location not in changed: changed.append(location)
                    if 'integrity' in member:
                        b = member['integrity']['blockSize']
                        member['integrity'].update(hash=digest(data),blocks=[digest(data[i:i+b]) for i in range(0,size,b)])
                member['offset'] = str(offset)
                member['size'] = size
                blocks.append(segment)
                offset += size
    visit(header)
    expected_modules = [] if descriptor.get('catalogOnly') else [descriptor['module']]
    if bootstrap_module:
        expected_modules.append(bootstrap_module['module'])
    if window_mode:
        expected_modules.append(window_mode['module'])
    if catalog_module:
        expected_modules.append(catalog_module['module'])
    expected_modules.extend(summary_modules)
    expected_modules.extend(location for location in runtime_modules if location not in expected_modules)
    expected_modules.extend(location for location in project_modules if location not in expected_modules)
    expected_modules.extend(location for location in local_modules if location not in expected_modules)
    expected_modules.extend(location for location in sidebar_modules if location not in expected_modules)
    if sorted(changed) != sorted(expected_modules):
        raise ValueError('Expected exactly the reviewed adaptation modules')
    raw = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode()
    padded = raw + b'\0' * (-len(raw) % 4)
    header_bytes = struct.pack('<II', len(padded) + 4, len(raw)) + padded
    return [struct.pack('<II', 4, len(header_bytes)) + header_bytes, *blocks], descriptor


CHUNK = 1024 * 1024


def plan_chunks(stream, plan):
    for segment in plan:
        if isinstance(segment, bytes):
            yield segment
            continue
        offset, remaining = segment
        stream.seek(offset)
        while remaining:
            data = stream.read(min(CHUNK, remaining))
            if not data:
                raise ValueError('Truncated reviewed ASAR')
            remaining -= len(data)
            yield data


def stream_digest(stream):
    stream.seek(0)
    result = hashlib.sha256()
    while data := stream.read(CHUNK):
        result.update(data)
    return result.hexdigest()


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode,
            info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def exists(path):
    return os.path.lexists(path)


def directory_chain(path):
    """Validate existing ancestors without creating any path or following aliases."""
    for item in reversed((path, *path.parents)):
        if exists(item) and not stat.S_ISDIR(item.lstat().st_mode):
            raise ValueError('Workspace adapter state is not a real directory')


@contextlib.contextmanager
def snapshot(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError('Expected a regular, unaliased workspace adapter file')
        yield stream
        if identity(os.fstat(stream.fileno())) != identity(before) or identity(path.lstat()) != identity(before):
            raise ValueError('Workspace adapter input changed while being verified')


def verified_backup(path, expected):
    with snapshot(path) as stream:
        if stream_digest(stream) != expected:
            raise ValueError('The preserved official ASAR backup differs')


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate workspace adapter receipt field')
        result[key] = value
    return result


def adaptation_variants(descriptor):
    # This V85-derived Debian chroot branch never activates the embedded Termux
    # runtime. Always strip Termux path rewrites and project-param injection
    # from every variant, while keeping the reviewed UI/sidebar/chroot provider
    # adaptations and legacy receipt compatibility.
    for variant in _adaptation_variants(descriptor):
        yield {**variant, 'termux_runtime': False, 'project_paths': False}


def _adaptation_variants(descriptor):
    if descriptor.get('phoneSidebar'):
        yield {'bootstrap': True, 'catalog_sync': True}
        # 1.0.0.8 through 1.0.0.11 applied the overlay to persistent rails too.
        if any(anchor['role'] == 'chat-only-reserve-rail' for module in descriptor['phoneSidebar']
               for anchor in module['replacements']):
            yield {'bootstrap': True, 'catalog_sync': True, 'reserve_rail': False}
        # Reconstruct the exact 1.0.0.7 overlay for receipt admission only.
        if any(anchor['role'].startswith('chat-only-') for module in descriptor['phoneSidebar']
               for anchor in module['replacements']):
            yield {'bootstrap': True, 'catalog_sync': True, 'chat_only': False}
        # Every older variant predates phoneSidebar, including summary updates.
        for variant in legacy_adaptation_variants(descriptor):
            yield {**variant, 'phone_sidebar': False}
        return
    yield from legacy_adaptation_variants(descriptor)


def legacy_adaptation_variants(descriptor):
    yield {'bootstrap': True, 'catalog_sync': True}
    if descriptor.get('termuxProjectPaths'):
        yield {'bootstrap': True, 'catalog_sync': True, 'project_paths': False}
    if descriptor.get('termuxRuntime'):
        yield {'bootstrap': True, 'catalog_sync': True, 'termux_runtime': False, 'project_paths': False}
    if descriptor.get('runningSummary'):
        yield {'bootstrap': True, 'catalog_sync': True, 'running_summary': False, 'termux_runtime': False, 'project_paths': False}
    if descriptor.get('catalogOnly'):
        return
    if descriptor.get('catalogSync'):
        yield {'bootstrap': True, 'catalog_sync': False, 'termux_runtime': False, 'project_paths': False}
    if descriptor.get('bootstrap'):
        yield {'bootstrap': False, 'catalog_sync': False, 'termux_runtime': False, 'project_paths': False}


def inspect_client(asar, state):
    """Read-only admission. Receipts never select or authenticate client bytes."""
    directory_chain(state)
    directory_chain(asar.parent)
    if asar.absolute().is_relative_to(state.absolute()):
        raise ValueError('Installed ASAR must be separate from its backup state')
    with snapshot(asar) as stream:
        current_identity = identity(os.fstat(stream.fileno()))
        current = stream_digest(stream)
    official = current if current in KNOWN else None
    original_path = asar if official else None
    if official is None:
        for candidate in KNOWN:
            backup = state / (candidate + '.official.asar')
            if not exists(backup):
                continue
            with snapshot(backup) as stream:
                if stream_digest(stream) != candidate:
                    raise ValueError('The preserved official ASAR backup differs')
                for variant in adaptation_variants(KNOWN[candidate]):
                    plan, _ = adaptation_plan(stream, candidate, **variant)
                    expected = hashlib.sha256()
                    for block in plan_chunks(stream, plan):
                        expected.update(block)
                    if expected.hexdigest() == current:
                        official, original_path = candidate, backup
                        break
            if official:
                break
    if official is None:
        raise ValueError('Client revision not reviewed for the Codex workspace provider')
    backup = state / (official + '.official.asar')
    if original_path == asar and exists(backup):
        verified_backup(backup, official)
    records = []
    with snapshot(original_path) as stream:
        if stream_digest(stream) != official:
            raise ValueError('Reviewed original ASAR changed')
        for variant in adaptation_variants(KNOWN[official]):
            plan, descriptor = adaptation_plan(stream, official, **variant)
            expected = hashlib.sha256()
            for block in plan_chunks(stream, plan):
                expected.update(block)
            record = {'provider': 'Codex', 'officialSha256': official, 'adaptedSha256': expected.hexdigest(),
                      'modifiedModule': descriptor['module'], 'backup': str(backup)}
            if variant['bootstrap'] and descriptor.get('bootstrap'):
                record['modifiedModules'] = [descriptor['module'], descriptor['bootstrap']['module']]
                if descriptor.get('windowMode'):
                    record['modifiedModules'].append(descriptor['windowMode']['module'])
            if variant['catalog_sync'] and descriptor.get('catalogSync'):
                modules = [] if descriptor.get('catalogOnly') else [descriptor['module']]
                record.setdefault('modifiedModules', modules).append(descriptor['catalogSync']['module'])
            if variant.get('running_summary', True) and descriptor.get('runningSummary'):
                modules = [] if descriptor.get('catalogOnly') else [descriptor['module']]
                record.setdefault('modifiedModules', modules).extend(item['module'] for item in descriptor['runningSummary'])
            if variant.get('termux_runtime', True) and descriptor.get('termuxRuntime'):
                modules = record.setdefault('modifiedModules', [descriptor['module']])
                modules.extend(item['module'] for item in descriptor['termuxRuntime'] if item['module'] not in modules)
            if variant.get('project_paths', True) and descriptor.get('termuxProjectPaths'):
                modules = record.setdefault('modifiedModules', [descriptor['module']])
                modules.extend(item['module'] for item in descriptor['termuxProjectPaths'] if item['module'] not in modules)
            if variant.get('phone_sidebar', True) and descriptor.get('phoneSidebar'):
                modules = record.setdefault('modifiedModules', [] if descriptor.get('catalogOnly') else [descriptor['module']])
                modules.extend(item['module'] for item in descriptor['phoneSidebar'] if item['module'] not in modules)
            if official == '504b6bad6b7cf41ef21af275bd3bb15f1bd43f79b8ef38188a12e62c9da443ad':
                modules = record.setdefault('modifiedModules', [])
                modules.extend(item['module'] for item in descriptor['androidDesktop'] if item['module'] not in modules)
            records.append(record)
    record = records[0]
    record_path = state / 'client-adapter.json'
    if exists(record_path):
        with snapshot(record_path) as stream:
            data = stream.read(65537)
        if len(data) > 65536 or json.loads(data, object_pairs_hook=unique_json) not in records:
            raise ValueError('Workspace adapter receipt differs from independently reviewed bytes')
    if identity(asar.lstat()) != current_identity:
        raise ValueError('Installed ASAR changed during compatibility validation')
    return record, current_identity, current == official, current != record['adaptedSha256']


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create_state(path):
    directory_chain(path)
    missing = []
    current = path
    while not exists(current):
        missing.append(current)
        current = current.parent
    for item in reversed(missing):
        item.mkdir(mode=0o700)
        sync_directory(item.parent)


def checkpoint(name):
    """Test injection point; production has no environment-controlled failpoint."""


def atomic_write(path, chunks, mode, before_publish=lambda: None):
    fd, temporary = tempfile.mkstemp(prefix='.codex-adapter-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            for data in chunks:
                stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        before_publish()
        checkpoint('before-rename:' + path.name)
        os.replace(temporary, path)
        checkpoint('after-rename:' + path.name)
        sync_directory(path.parent)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def original_chunks(path, expected):
    with snapshot(path) as stream:
        actual = hashlib.sha256()
        while data := stream.read(CHUNK):
            actual.update(data)
            yield data
        if actual.hexdigest() != expected:
            raise ValueError('Reviewed original ASAR changed before backup publication')


def adapted_chunks(backup, record):
    with snapshot(backup) as stream:
        if stream_digest(stream) != record['officialSha256']:
            raise ValueError('The preserved official ASAR backup differs')
        # adaptation_plan defaults enable Termux rewrites, while chroot variants
        # disable them. Reproduce the exact variant selected by inspect_client so
        # the written bytes always match the reviewed receipt digest.
        selected = None
        for variant in adaptation_variants(KNOWN[record['officialSha256']]):
            plan, _ = adaptation_plan(stream, record['officialSha256'], **variant)
            expected = hashlib.sha256()
            for block in plan_chunks(stream, plan):
                expected.update(block)
            if expected.hexdigest() == record['adaptedSha256']:
                selected = plan
                break
        if selected is None:
            raise ValueError('Recomputed workspace adaptation differs')
        yield from plan_chunks(stream, selected)


def install(asar, state, check_only=False, *, expected_official=None):
    record, observed, original, needs_update = inspect_client(asar, state)
    admitted_official = record['officialSha256']
    if expected_official is not None and admitted_official != expected_official:
        raise ValueError('Sibling webview ASAR differs from the reviewed client pair')
    webview = KNOWN[admitted_official].get('webview')
    webview_result = None
    if webview:
        # Admit both archives before creating state or modifying either one.
        # Each archive retains its own backup and recoverable atomic receipt.
        webview_result = install(asar.with_name('webview.asar'), state / 'webview', True,
                                 expected_official=webview['sha256'])
    if check_only:
        sibling_update = webview_result is not None and webview_result['clientState'] != 'adapted'
        result = {'status': 'verified', 'clientState': 'original' if original else
                  ('upgrade-required' if needs_update or sibling_update else 'adapted'), **record}
        if webview_result is not None:
            result['webview'] = webview_result
        return result
    # Admission precedes even state/lock creation. This lease serializes our
    # installers; it is not a boundary against hostile concurrent same-UID code.
    create_state(state)
    lock_path = state / 'install.lock'
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'r+b') as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Invalid workspace adapter installation lease')
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.fsync(lock.fileno())
        sync_directory(state)
        record, observed, original, needs_update = inspect_client(asar, state)
        if record['officialSha256'] != admitted_official:
            raise ValueError('Client revision changed before adaptation')
        if webview:
            # A crash between archive publications is retried from the verified
            # originals. The desktop starts only after both adaptations succeed.
            webview_result = install(asar.with_name('webview.asar'), state / 'webview',
                                     expected_official=webview['sha256'])
        backup = state / (record['officialSha256'] + '.official.asar')
        if needs_update:
            if not exists(backup):
                def absent_backup():
                    if exists(backup):
                        raise ValueError('Official ASAR backup appeared during publication')
                atomic_write(backup, original_chunks(asar, record['officialSha256']), 0o600, absent_backup)
            # An earlier process may have died immediately after the rename.
            with snapshot(backup) as stream:
                if stream_digest(stream) != record['officialSha256']:
                    raise ValueError('The preserved official ASAR backup differs')
                os.fsync(stream.fileno())
            sync_directory(state)
            checkpoint('after-backup')
            def unchanged_asar():
                if identity(asar.lstat()) != observed:
                    raise ValueError('Installed ASAR changed before activation')
            atomic_write(asar, adapted_chunks(backup, record), observed[3] & 0o777, unchanged_asar)
            checkpoint('after-asar')
        else:
            # Recovery also makes an earlier ASAR publication durable before
            # publishing its receipt; reconstructing that receipt needs no guess.
            with snapshot(asar) as stream:
                os.fsync(stream.fileno())
            sync_directory(asar.parent)
        record_path = state / 'client-adapter.json'
        if not exists(record_path) or json.loads(record_path.read_bytes(), object_pairs_hook=unique_json) != record:
            atomic_write(record_path, [json.dumps(record, indent=2).encode('utf-8')], 0o600)
            checkpoint('after-receipt')
        else:
            with snapshot(record_path) as stream:
                os.fsync(stream.fileno())
            sync_directory(state)
        sibling_changed = webview_result is not None and webview_result['status'] != 'current'
        result = {'status': 'adapted' if original else
                  ('upgraded' if needs_update or sibling_changed else 'current'), **record}
        if webview_result is not None:
            result['webview'] = webview_result
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asar', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--check', action='store_true', help='Verify compatibility without creating or changing any file')
    args = parser.parse_args()
    print(json.dumps(install(args.asar, args.state, args.check)))


if __name__ == '__main__':
    main()
