"""Link actual full-mode scheduler selection without launching a guest."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--build',type=Path,required=True);args=parser.parse_args()
    build=args.build.resolve(strict=True);base=Path(__file__).resolve().parent;overlay=base/'overlay';src=overlay/'target/scumm'
    entries=json.loads((build/'compile_commands.json').read_text());entry=next(e for e in entries if e['file'].endswith('/target/scumm/multi.c'))
    base_cmd=shlex.split(entry['command']);base_cmd[1:1]=['-iquote',str(overlay),'-iquote',str(src),'-ffunction-sections','-fdata-sections']
    for flag in ('-MQ','-MF'):
        i=base_cmd.index(flag);del base_cmd[i:i+2]
    base_cmd.remove('-MD')
    with tempfile.TemporaryDirectory(prefix='room-slot-selection-',dir=build.parent) as tmp:
        objects=[]
        for i,path in enumerate((base/'test_room_selection_boundary.c',src/'helper.c',src/'multi.c',src/'room_exec_view.c',src/'source_view.c')):
            obj=Path(tmp)/f'{i}.o';cmd=base_cmd.copy();cmd[cmd.index('-o')+1]=str(obj);cmd[-1]=str(path);subprocess.run(cmd,cwd=build,check=True);objects.append(str(obj))
        libs=shlex.split(subprocess.check_output(['pkg-config','--libs','glib-2.0','gio-2.0'],text=True))
        strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
        binary=Path(tmp)/'test';subprocess.run(['cc',strip,*objects,str(build/'libqemuutil.a'),*libs,'-lz','-lm','-o',str(binary)],cwd=build,check=True);subprocess.run([str(binary)],check=True)
if __name__=='__main__':main()
