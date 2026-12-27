"""Prepare an offline Wine/QEMU runtime from a trusted Linux initramfs.

The base must contain Wine64, Xvfb, Python3 and x86_64-w64-mingw32-gcc.
The supplied base is preserved. No games or project files enter the runtime.
"""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat

# The qualification base also contains an old Python environment, tests and DOSBox
# build. Initramfs files occupy guest RAM: retaining those can starve Wine startup.
OMIT=('opt/venv','opt/tests','opt/probes','opt/dosbox-x',
      'usr/share/doc','usr/share/man','var/lib/apt/lists','var/cache/apt')


def compact_base(base, output, *, extra_omit=()):
    """Stream trusted gzip/newc files into a new archive without extracting on host."""
    omitted=0;retained=0
    omit = (*OMIT, *extra_omit)
    with gzip.open(base,'rb') as source:
        while True:
            first=source.read(1)
            while first==b'\0':first=source.read(1) # conventional cpio block padding
            if not first:break
            header=first+source.read(109)
            if len(header)!=110 or header[:6]!=b'070701':
                raise ValueError('Wine base must be a gzip-compressed newc initramfs')
            fields=[int(header[6+i*8:14+i*8],16) for i in range(13)]
            mode,nlink,size,namesize=fields[1],fields[4],fields[6],fields[11]
            if not 2<=namesize<=4096 or not 0<=size<=1024*1024*1024:
                raise ValueError('CPIO member exceeds runtime preparation budget')
            encoded=source.read(namesize);padding=source.read(-(110+namesize)%4)
            if (len(encoded)!=namesize or not encoded.endswith(b'\0')
                    or len(padding)!=-(110+namesize)%4):
                raise ValueError('Truncated CPIO member name')
            path=PurePosixPath(encoded[:-1].decode())
            if path.is_absolute() or '..' in path.parts or b'\0' in encoded[:-1]:
                raise ValueError('Non-local CPIO runtime path')
            # Match the path Linux will use, including ./ and repeated separators.
            name=str(path)
            if nlink>1 and not stat.S_ISDIR(mode):
                raise ValueError('Expand CPIO hard links before preparing the Wine runtime')
            keep=not any(name==prefix or name.startswith(prefix+'/') for prefix in omit)
            if keep:output.write(header+encoded+padding);retained+=size
            else:omitted+=size
            remaining=size
            while remaining:
                chunk=source.read(min(8*1024*1024,remaining))
                if not chunk:raise ValueError('Truncated CPIO runtime data')
                if keep:output.write(chunk)
                remaining-=len(chunk)
            padding=source.read(-size%4)
            if len(padding)!=-size%4:
                raise ValueError('Truncated CPIO runtime padding')
            if keep:output.write(padding)
    return {'retained_base_bytes':retained,'omitted_bytes':omitted,'omitted_prefixes':omit}


def resources():
    root = Path(__file__).with_name('wine_guest')
    return {'init':root/'init.sh', 'opt/fdisbull/agent.c':root/'agent.c',
            'opt/fdisbull/broker.py':root/'broker.py','opt/fdisbull/selftest.c':root/'selftest.c',
            'opt/fdisbull/selftest32.c':root/'selftest32.c'}


def prepare(base, output, *, resource_files=None, extra_omit=(), uncompressed=False):
    base = Path(base).expanduser().resolve(strict=True)
    output = Path(output).expanduser()
    receipt = output.with_suffix(output.suffix+'.json')
    if type(uncompressed) is not bool:
        raise ValueError('uncompressed must be a Boolean')

    def member(raw, **options):
        if uncompressed:
            return nullcontext(raw)
        return gzip.GzipFile(fileobj=raw, mode='wb', mtime=0, **options)

    if receipt.exists() or receipt.is_symlink():
        raise FileExistsError(receipt)
    records = {}
    raw = output.open('xb')
    try:
        with raw:
            with member(raw, compresslevel=1) as stream:
                compaction=compact_base(base,stream,extra_omit=extra_omit)
            # Linux accepts concatenated newc archives, including uncompressed
            # members. New /init replaces the base launcher on the private copy.
            with member(raw) as stream:
                def emit(name, data, mode, inode):
                    encoded=name.encode()+b'\0'
                    fields=(inode,mode,0,0,1,0,len(data),0,0,0,0,len(encoded),0)
                    stream.write(b'070701'+b''.join(f'{v:08x}'.encode() for v in fields)+encoded)
                    stream.write(b'\0'*(-(110+len(encoded))%4));stream.write(data)
                    stream.write(b'\0'*(-len(data)%4))
                emit('opt/fdisbull',b'',stat.S_IFDIR|0o755,1)
                directories={'opt','opt/fdisbull'}
                inode=2
                for name,path in (resources() if resource_files is None else resource_files).items():
                    relative=PurePosixPath(name)
                    if relative.is_absolute() or '..' in relative.parts:
                        raise ValueError('Runtime resources require local relative paths')
                    for parent in reversed(relative.parents):
                        directory=str(parent)
                        if directory!='.' and directory not in directories:
                            emit(directory,b'',stat.S_IFDIR|0o755,inode);inode+=1;directories.add(directory)
                    data=path.read_bytes();records[name]=hashlib.sha256(data).hexdigest()
                    emit(name,data,stat.S_IFREG|0o755,inode);inode+=1
                emit('TRAILER!!!',b'',0,inode)
        with base.open('rb') as stream:base_hash=hashlib.file_digest(stream,'sha256').hexdigest()
        with output.open('rb') as stream:output_hash=hashlib.file_digest(stream,'sha256').hexdigest()
        result={'base_sha256':base_hash,'runtime_sha256':output_hash,'resources':records,**compaction}
        if uncompressed:
            result['compression']='none'
        with receipt.open('x') as evidence:
            evidence.write(json.dumps(result,indent=2)+'\n')
        return result
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-initramfs',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();print(json.dumps(prepare(args.base_initramfs,args.output),indent=2))

if __name__=='__main__':main()
