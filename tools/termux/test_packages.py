"""Exercise prefix relocation with real archive formats, including retries."""
import hashlib
import gzip
import io
import tarfile
import unittest
import relocate_packages as packages


def tar(entries, *, format=tarfile.PAX_FORMAT):
    output=io.BytesIO()
    with tarfile.open(fileobj=output,mode='w:gz',format=format) as archive:
        for name,body in entries:
            info=name if isinstance(name,tarfile.TarInfo) else tarfile.TarInfo(name)
            if info.isfile(): info.size=len(body)
            archive.addfile(info,io.BytesIO(body) if info.isfile() else None)
    return output.getvalue()


def raw_header_types(archive):
    """Inspect physical headers: tarfile's reader normally hides PAX entries."""
    data=gzip.decompress(archive)
    offset=0
    result=[]
    while data[offset:offset+512].strip(b'\0'):
        header=data[offset:offset+512]
        result.append(header[156:157])
        size=int(header[124:136].strip(b'\0 '),8)
        offset+=512+((size+511)//512)*512
    return result


class RelocationTests(unittest.TestCase):
    def deb(self,path=None):
        name=path or packages.ORIGINAL.lstrip('/')+'/usr/bin/example'
        body=b'\x00\xff'+packages.ORIGINAL.encode()+b'/usr/lib\x00'
        return packages.ar_archive([('debian-binary',b'2.0\n'),
            ('control.tar.gz',tar([('control',b'Package: example\nVersion: 1\nArchitecture: aarch64\n'),
                                   ('md5sums',b'old\n')])),('data.tar.gz',tar([(name,body)]))])

    def test_binary_prefix_and_paths_and_md5_are_updated(self):
        target='/data/data/com.ai.codex/env'
        raw=packages.transform(self.deb(),target)
        members=dict(packages.ar_members(raw))
        with tarfile.open(fileobj=io.BytesIO(members['data.tar.gz'])) as archive:
            item=archive.getmembers()[0]
            self.assertEqual(item.name,target.lstrip('/')+'/usr/bin/example')
            body=archive.extractfile(item).read()
            self.assertIn(target.encode(),body)
            self.assertNotIn(packages.ORIGINAL.encode(),body)
        with tarfile.open(fileobj=io.BytesIO(members['control.tar.gz'])) as archive:
            sums=archive.extractfile('md5sums').read().decode()
        self.assertEqual(sums,hashlib.md5(body).hexdigest()+'  '+item.name+'\n')
        self.assertEqual(packages.transform(raw,target),raw)

    def test_rejects_outside_root_and_traversal(self):
        for name in ('etc/passwd',packages.ORIGINAL.lstrip('/')+'/../escape'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                packages.transform(self.deb(name),'/data/data/com.ai.codex/env')

    def test_cannot_change_elf_offsets_by_lengthening_prefix(self):
        with self.assertRaises(ValueError): packages.transform(self.deb(),'/longer/prefix')

    def test_rejects_duplicate_ar_payload(self):
        raw=self.deb()
        bad=packages.ar_archive(list(packages.ar_members(raw))+[('data.tar.gz',b'other')])
        with self.assertRaises(ValueError): packages.transform(bad,'/data/data/com.ai.codex/env')

    def test_pax_input_becomes_dpkg_compatible_gnu_archives(self):
        target='/data/data/com.ai.codex/env'
        original=packages.ORIGINAL.lstrip('/')
        name=original+'/usr/share/example/'+('long-name-'*15)+'.txt'
        body=(packages.ORIGINAL+'/usr/lib/example').encode()
        regular=tarfile.TarInfo(name)
        regular.mode=0o755;regular.uid=123;regular.gid=456;regular.mtime=1700000000.125
        symbolic=tarfile.TarInfo(original+'/usr/lib/example-symbolic')
        symbolic.type=tarfile.SYMTYPE;symbolic.linkname='/'+name
        hard=tarfile.TarInfo(original+'/usr/lib/example-hard')
        hard.type=tarfile.LNKTYPE;hard.linkname=name
        control=tarfile.TarInfo('control');control.mtime=1700000000.125
        source=packages.ar_archive([('debian-binary',b'2.0\n'),
            ('control.tar.gz',tar([(control,b'Package: example\nVersion: 1\nArchitecture: aarch64\n'),('md5sums',b'old\n')])),
            ('data.tar.gz',tar([(regular,body),(symbolic,b''),(hard,b'')]))])
        source_members=dict(packages.ar_members(source))
        self.assertIn(b'x',raw_header_types(source_members['data.tar.gz']))
        self.assertIn(b'x',raw_header_types(source_members['control.tar.gz']))
        transformed=packages.transform(source,target)
        members=dict(packages.ar_members(transformed))
        for archive_name in ('control.tar.gz','data.tar.gz'):
            with self.subTest(archive=archive_name):
                self.assertNotIn(b'x',raw_header_types(members[archive_name]))
                self.assertNotIn(b'g',raw_header_types(members[archive_name]))
        self.assertIn(b'L',raw_header_types(members['data.tar.gz']))
        self.assertIn(b'K',raw_header_types(members['data.tar.gz']))
        relocated=name.replace(original,target.lstrip('/'),1)
        with tarfile.open(fileobj=io.BytesIO(members['data.tar.gz'])) as archive:
            item=archive.getmember(relocated)
            self.assertEqual(archive.extractfile(item).read(),body.replace(packages.ORIGINAL.encode(),target.encode()))
            self.assertEqual((item.mode,item.uid,item.gid,item.mtime),(0o755,123,456,1700000000))
            self.assertEqual(archive.getmember(target.lstrip('/')+'/usr/lib/example-symbolic').linkname,'/'+relocated)
            self.assertEqual(archive.getmember(target.lstrip('/')+'/usr/lib/example-hard').linkname,relocated)
        self.assertEqual(packages.transform(transformed,target),transformed)


if __name__=='__main__': unittest.main()
