"""Prepare the DOSBox/QEMU profile from a trusted Linux base and explicit ELF."""
import argparse
import json
from pathlib import Path

from fdisbull_core import pipe_rpc

from .wine_runtime import prepare as prepare_base


def resources():
    root=Path(__file__).parent
    shared=Path(pipe_rpc.__file__).parent
    return {'init':root/'dos_guest/init.sh','opt/fdisbull/dos_broker.py':root/'dos_guest/broker.py',
            'opt/fdisbull/remote/__init__.py':root/'dos_guest/__init__.py',
            'opt/fdisbull/remote/debug_errors.py':root/'debug_errors.py',
            'opt/fdisbull/remote/dosbox_rpc.py':root/'dosbox_rpc.py',
            'opt/fdisbull/remote/dos_launch_profile.py':root/'dos_launch_profile.py',
            'opt/fdisbull/fdisbull_core/__init__.py':shared/'__init__.py',
            'opt/fdisbull/fdisbull_core/pipe_rpc.py':shared/'pipe_rpc.py'}


# The shared qualification base includes a Windows toolchain. The DOS
# broker only needs the Linux environment, Python and the native DOSBox
# dependencies. Never drop general library or driver directories.
_DOS_ONLY_OMIT = (
    'usr/lib/x86_64-linux-gnu/wine', 'usr/lib/gcc', 'usr/libexec/gcc',
    'usr/x86_64-w64-mingw32', 'usr/share/mingw-w64', 'usr/include',
    'usr/bin/x86_64-w64-mingw32-lto-dump-win32', 'usr/bin/x86_64-linux-gnu-lto-dump-13',
)


def prepare(base,output,dosbox,*,dos_only_cpio=False):
    if type(dos_only_cpio) is not bool:
        raise ValueError('dos_only_cpio must be a Boolean')
    path=Path(dosbox).expanduser().resolve(strict=True)
    with path.open('rb') as stream:header=stream.read(20)
    if header[:6]!=b'\x7fELF\x02\x01' or header[18:20]!=b'\x3e\x00':raise ValueError('DOS guest requires a Linux x86-64 ELF DOSBox executable')
    files=dict(resources(),**{'opt/fdisbull/dosbox-x':path})
    if dos_only_cpio:
        # Remove previous copies of exactly the paths replaced in the overlay.
        # In particular, do not unpack the large DOSBox executable twice.
        return prepare_base(base, output, resource_files=files,
                            extra_omit=(*_DOS_ONLY_OMIT, *files), uncompressed=True)
    return prepare_base(base,output,resource_files=files)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('base-initramfs','output','dosbox'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--dos-only-cpio', action='store_true',
        help='Write raw newc for the DOSBox guest, omitting the Wine toolchain and superseded files')
    args=parser.parse_args()
    print(json.dumps(prepare(args.base_initramfs, args.output, args.dosbox,
                             dos_only_cpio=args.dos_only_cpio), indent=2))


if __name__=='__main__':main()
