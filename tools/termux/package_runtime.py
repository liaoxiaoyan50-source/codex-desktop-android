"""Package pinned Termux debs for the embedded runtime, without CLI logic patches.

Package bytes retain their original installation prefix. The Android installer
relocates that prefix to an equally sized, app-owned root. Both original and
installed identities are recorded; this is a relocated Termux distribution,
not an unchanged OpenAI binary or a general Debian userspace.
"""
import argparse
import hashlib
import gzip
import io
import json
from pathlib import Path, PurePosixPath
import tarfile

SOURCE_ROOT = '/data/data/com.termux/files'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ar_members(data):
    if not data.startswith(b'!<arch>\n'):
        raise ValueError('Not a Debian ar archive')
    position = 8
    seen = set()
    while position < len(data):
        header = data[position:position + 60]
        if len(header) != 60 or header[58:] != b'`\n':
            raise ValueError('Invalid Debian archive header')
        name = header[:16].decode('ascii').strip().rstrip('/')
        size = int(header[48:58])
        position += 60
        if name in seen or size < 0 or position + size > len(data):
            raise ValueError('Invalid Debian archive member')
        seen.add(name)
        yield name, data[position:position + size]
        position += size + size % 2


def relative(name):
    value = PurePosixPath(name.removeprefix('./').lstrip('/'))
    source = PurePosixPath(SOURCE_ROOT.lstrip('/'))
    if '..' in value.parts or not value.is_relative_to(source):
        raise ValueError('Package entry outside Termux root: ' + name)
    value = value.relative_to(source)
    if str(value) == '.':
        return None
    return value.as_posix()


def collect(lock, cache):
    if lock.get('schema') != 'codex.termux.packages.v1':
        raise ValueError('Unsupported Termux package lock')
    entries = {}
    status = []
    for row in lock['packages']:
        data = (cache / (row['SHA256'] + '.deb')).read_bytes()
        if digest(data) != row['SHA256'] or len(data) != int(row['Size']):
            raise ValueError('Termux package checksum differs: ' + row['Package'])
        members = dict(ar_members(data))
        names = [name for name in members if name.startswith('data.tar.') or name == 'data.tar']
        if len(names) != 1:
            raise ValueError('Debian archive has no unique payload')
        controls = [name for name in members if name.startswith('control.tar')]
        if len(controls) != 1:
            raise ValueError('Debian archive has no unique control data')
        with tarfile.open(fileobj=io.BytesIO(members[controls[0]]), mode='r:*') as control:
            for item in control:
                if not item.isfile():
                    continue
                name = item.name.removeprefix('./')
                body = control.extractfile(item).read()
                if name == 'control':
                    status.append(body.decode().rstrip() + '\nStatus: install ok installed\n')
                elif name in {'preinst', 'postinst', 'prerm', 'postrm', 'conffiles', 'triggers'}:
                    entries['usr/var/lib/dpkg/info/' + row['Package'] + '.' + name] = {
                        'type': 'file', 'data': body, 'mode': 0o755 if name.endswith(('inst','rm')) else 0o644}
        package_paths = []
        with tarfile.open(fileobj=io.BytesIO(members[names[0]]), mode='r:*') as tar:
            for item in tar:
                # Debian archives include the leading data/data/... directories.
                if item.isdir():
                    continue
                name = relative(item.name)
                if name is None:
                    continue
                package_paths.append(SOURCE_ROOT + '/' + name)
                mode = 0o755 if item.mode & 0o111 else 0o644
                if item.isfile():
                    entry = {'type': 'file', 'data': tar.extractfile(item).read(), 'mode': mode}
                elif item.issym():
                    entry = {'type': 'symlink', 'target': item.linkname, 'mode': 0o777}
                elif item.islnk():
                    entry = {'type': 'hardlink', 'target': relative(item.linkname), 'mode': mode}
                else:
                    raise ValueError('Unsupported Termux archive entry: ' + name)
                if name in entries and entries[name] != entry:
                    raise ValueError('Conflicting Termux package files: ' + name)
                entries[name] = entry
        entries['usr/var/lib/dpkg/info/' + row['Package'] + '.list'] = {
            'type': 'file', 'data': ('\n'.join(package_paths) + '\n').encode(), 'mode': 0o644}
    # Maintainer scripts cannot execute while assembling a cross-platform APK.
    # Select the upstream linker-compatible preload variant explicitly.
    preload = 'usr/lib/libtermux-exec-linker-ld-preload.so'
    if preload not in entries:
        raise ValueError('Termux linker execution support is missing')
    entries['usr/lib/libtermux-exec-ld-preload.so'] = {
        'type': 'symlink', 'target': 'libtermux-exec-linker-ld-preload.so', 'mode': 0o777}
    entries['usr/var/lib/dpkg/status'] = {
        'type': 'file', 'data': ('\n'.join(status) + '\n').encode(), 'mode': 0o644}
    entries['usr/libexec/codex/relocate_packages.py'] = {
        'type': 'file', 'data': Path(__file__).with_name('relocate_packages.py').read_bytes().replace(b'\r\n', b'\n'), 'mode': 0o644}
    hook = SOURCE_ROOT + '/usr/bin/python3 ' + SOURCE_ROOT + '/usr/libexec/codex/relocate_packages.py'
    entries['usr/etc/apt/apt.conf.d/99codex-prefix'] = {
        'type': 'file', 'data': ('Dir::Cache::archives "' + SOURCE_ROOT + '/usr/var/cache/apt/archives";\n'
            'DPkg::Pre-Install-Pkgs { "' + hook + '"; };\n').encode(), 'mode': 0o644}
    for name, entry in list(entries.items()):
        if entry['type'] == 'hardlink':
            target = entry['target']
            visited = {name}
            while entries[target]['type'] == 'hardlink':
                if target in visited:
                    raise ValueError('Cyclic package hardlink')
                visited.add(target)
                target = entries[target]['target']
            if entries[target]['type'] != 'file':
                raise ValueError('Package hardlink is not a regular file')
            entries[name] = {**entries[target], 'mode': entry['mode']}
    for required in ('usr/bin/codex', 'usr/bin/codex-code-mode-host', 'usr/bin/bash',
                     'usr/bin/python3', 'usr/bin/node', 'usr/bin/git', 'usr/bin/rg'):
        if required not in entries:
            raise ValueError('Required Termux program is missing: ' + required)
    return entries


def build(lock_path, cache, output):
    lock_bytes = lock_path.read_bytes()
    lock = json.loads(lock_bytes)
    entries = collect(lock, cache)
    destination = output / 'termux-runtime'
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / 'runtime.tgz'
    inventory = []
    with archive.open('wb') as output, gzip.GzipFile(fileobj=output, mode='wb', filename='', mtime=0, compresslevel=6) as compressed, \
            tarfile.open(fileobj=compressed, mode='w|') as tar:
        for name, entry in sorted(entries.items()):
            info = tarfile.TarInfo(name)
            info.mode = entry['mode']
            if entry['type'] == 'file':
                data = entry['data']
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
                inventory.append({'path': name, 'type': 'file', 'bytes': len(data),
                                  'sha256': digest(data), 'mode': info.mode})
            else:
                info.type = tarfile.SYMTYPE
                info.linkname = entry['target']
                tar.addfile(info)
                inventory.append({'path': name, 'type': 'symlink', 'target': info.linkname})
    manifest = {'schema': 'codex.termux.runtime.v1', 'architecture': 'aarch64',
                'codexVersion': next(p['Version'] for p in lock['packages'] if p['Package'] == 'codex'),
                'sourceRoot': SOURCE_ROOT, 'prefixRelocation': 'equal-length-v1',
                'packageLockSha256': digest(lock_bytes), 'archiveBytes': archive.stat().st_size,
                'archiveSha256': digest(archive.read_bytes()), 'files': inventory}
    (destination / 'packages.lock.json').write_bytes(lock_bytes)
    (destination / 'manifest.json').write_text(json.dumps(manifest, separators=(',', ':')) + '\n')
    print(json.dumps({k: v for k, v in manifest.items() if k != 'files'}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    arguments = parser.parse_args()
    build(arguments.lock, arguments.cache, arguments.output)
