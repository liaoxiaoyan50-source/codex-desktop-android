"""APT pre-install hook for the embedded, app-private Termux installation.

APT authenticates upstream packages first. Only their installation prefix is
relocated here; Codex source, protocol, approval and execution logic are untouched.
"""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import sys
import tarfile
import tempfile

# Do not merge this literal: the APK installer relocates contiguous prefix bytes.
ORIGINAL = '/data/data/' + 'com.termux' + '/files'


def ar_members(data):
    if not data.startswith(b'!<arch>\n'):
        raise ValueError('Not a Debian archive')
    offset = 8
    seen = set()
    while offset < len(data):
        header = data[offset:offset + 60]
        if len(header) != 60 or header[58:] != b'`\n':
            raise ValueError('Invalid Debian archive')
        size = int(header[48:58])
        offset += 60
        if size < 0 or offset + size > len(data):
            raise ValueError('Truncated Debian archive')
        name = header[:16].decode().strip().rstrip('/')
        if name in seen: raise ValueError('Duplicate Debian archive member')
        seen.add(name)
        yield name, data[offset:offset + size]
        offset += size + size % 2


def ar_archive(members):
    output = io.BytesIO()
    output.write(b'!<arch>\n')
    for name, data in members:
        header = f'{name+"/":<16}{0:<12}{0:<6}{0:<6}{"100644":<8}{len(data):<10}`\n'.encode()
        if len(header) != 60:
            raise ValueError('Invalid Debian archive member name')
        output.write(header); output.write(data)
        if len(data) % 2: output.write(b'\n')
    return output.getvalue()


def transform(data, target):
    if len(target.encode()) != len(ORIGINAL.encode()):
        raise ValueError('Embedded Termux installation prefix differs in length')
    members = dict(ar_members(data))
    payloads = [name for name in members if name.startswith('data.tar')]
    controls = [name for name in members if name.startswith('control.tar')]
    if len(payloads) != 1 or len(controls) != 1:
        raise ValueError('Package has no unique control/data archive')
    output = io.BytesIO()
    md5sums = []
    with gzip.GzipFile(fileobj=output, mode='wb', filename='', mtime=0) as compressed:
        # Termux dpkg cannot unpack PAX extended headers. GNU format supports
        # the long paths/link targets found in upstream packages without them.
        with tarfile.open(fileobj=compressed, mode='w|', format=tarfile.GNU_FORMAT) as destination, \
                tarfile.open(fileobj=io.BytesIO(members[payloads[0]]), mode='r:*') as source:
            for item in source:
                name = item.name.removeprefix('./').lstrip('/')
                path = PurePosixPath(name)
                if '..' in path.parts or '\\' in name:
                    raise ValueError('Unsafe package path')
                source_root = ORIGINAL.lstrip('/')
                installed_root = target.lstrip('/')
                if name == installed_root or name.startswith(installed_root + '/'):
                    pass  # APT may retry a previously prepared cached archive.
                elif not name.startswith(source_root + '/') and name != source_root:
                    if item.isdir() and PurePosixPath(ORIGINAL.lstrip('/')).is_relative_to(path):
                        continue
                    raise ValueError('Package leaves the Termux installation')
                item.name = name.replace(ORIGINAL.lstrip('/'), target.lstrip('/'), 1)
                item.pax_headers = {key: value for key, value in item.pax_headers.items() if key not in ('path', 'linkpath', 'size')}
                if item.issym() or item.islnk():
                    item.linkname = item.linkname.replace(ORIGINAL, target)
                    if item.islnk(): item.linkname = item.linkname.replace(ORIGINAL.lstrip('/'), target.lstrip('/'))
                    destination.addfile(item)
                elif item.isfile():
                    body = source.extractfile(item).read().replace(ORIGINAL.encode(), target.encode())
                    item.size = len(body)
                    destination.addfile(item, io.BytesIO(body))
                    md5sums.append(hashlib.md5(body).hexdigest() + '  ' + item.name)
                elif item.isdir(): destination.addfile(item)
                else: raise ValueError('Unsupported Debian package entry')
    payload = output.getvalue()
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode='wb', filename='', mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode='w|', format=tarfile.GNU_FORMAT) as destination, \
                tarfile.open(fileobj=io.BytesIO(members[controls[0]]), mode='r:*') as source:
            for item in source:
                name = item.name.removeprefix('./')
                if PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or '\\' in name:
                    raise ValueError('Unsafe Debian control path')
                item.pax_headers = {key: value for key, value in item.pax_headers.items() if key not in ('path','linkpath','size')}
                if item.isfile():
                    body = ('\n'.join(md5sums) + '\n').encode() if name == 'md5sums' else \
                        source.extractfile(item).read().replace(ORIGINAL.encode(), target.encode()).replace(
                            ORIGINAL.lstrip('/').encode(), target.lstrip('/').encode())
                    item.size = len(body)
                    destination.addfile(item, io.BytesIO(body))
                elif item.isdir(): destination.addfile(item)
                else: raise ValueError('Unsupported Debian control entry')
    return ar_archive([('debian-binary', b'2.0\n'), ('control.tar.gz', output.getvalue()), ('data.tar.gz', payload)])


def main():
    prefix = Path(os.environ.get('TERMUX__PREFIX') or os.environ['PREFIX'])
    target = os.environ.get('TERMUX__ROOTFS') or str(prefix.parent)
    log = prefix / 'var/log/codex-package-relocations.jsonl'
    log.parent.mkdir(parents=True, exist_ok=True)
    for line in sys.stdin:
        path = Path(line.rstrip('\n'))
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise ValueError('APT supplied an invalid package file')
        original = path.read_bytes()
        transformed = transform(original, target)
        descriptor, temporary = tempfile.mkstemp(prefix='.codex-relocate-', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'wb') as output:
                output.write(transformed); output.flush(); os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        with log.open('a') as output:
            output.write(json.dumps({'packageFile': path.name, 'sourceSha256': hashlib.sha256(original).hexdigest(),
                                     'installedArchiveSha256': hashlib.sha256(transformed).hexdigest()}) + '\n')


if __name__ == '__main__': main()
