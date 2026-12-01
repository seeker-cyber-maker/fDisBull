#!/usr/bin/env python3
"""Compile/run costume catalog host fixture using configured QEMU flags."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--build',type=Path,required=True)
    args=parser.parse_args();build=args.build.resolve(strict=True);source=Path(__file__).resolve().parent
    commands=json.loads((build/'compile_commands.json').read_text())
    entry=next(x for x in commands if x['file'].endswith('actor_catalog.c'))
    base=shlex.split(entry['command']);base.insert(1,'-I'+str(source));base.insert(1,'-I'+str(source/'overlay/target/scumm'))
    for flag in ('-MQ','-MF'):
        i=base.index(flag);del base[i:i+2]
    base.remove('-MD')
    files=[source/'overlay/target/scumm/room_owned_catalog.c',
           source/'overlay/target/scumm/room_lifecycle.c',
           source/'test_room_owned_catalog.c']
    with tempfile.TemporaryDirectory(prefix='presentation-catalog-test-',dir=build.parent) as tmp:
        outputs=[]
        for i,path in enumerate(files):
            obj=Path(tmp)/f'{i}.o';cmd=base.copy();cmd[cmd.index('-o')+1]=str(obj);cmd[-1]=str(path)
            subprocess.run(cmd,cwd=build,check=True);outputs.append(str(obj))
        libs=shlex.split(subprocess.check_output(['pkg-config','--libs','glib-2.0','gio-2.0'],text=True))
        executable=Path(tmp)/'test';subprocess.run(['cc',*outputs,str(build/'libqemuutil.a'),*libs,'-lz','-lm','-o',str(executable)],cwd=build,check=True)
        result=subprocess.check_output([str(executable)],text=True).strip()
        from room_owned_composition import I32,U32,U8,ARRAYS,room_owned_bytes
        row={k:0 for k in I32+U32+U8};row.update({k:[0]*n for k,(n,_) in ARRAYS.items()});row.update(palette_dirty_min=-1,palette_dirty_max=255);row["main_top"][0]=65535
        dos, amiga = result.splitlines()
        baseline = room_owned_bytes(row,2,1,0,"a"*64)
        assert dos == baseline.hex()
        assert amiga == (b"RMO2" + baseline[4:5] + b"\x02" + baseline[6:] + b"\x01").hex()
if __name__=='__main__':main()
