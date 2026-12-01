#!/usr/bin/env python3
import argparse,json,shlex,subprocess,tempfile
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--build',type=Path,required=True);a=p.parse_args();build=a.build.resolve(strict=True);here=Path(__file__).resolve().parent;src=here/'overlay/target/scumm'
 commands=json.loads((build/'compile_commands.json').read_text());entry=next(x for x in commands if x['file'].endswith('actor_catalog.c'));base=shlex.split(entry['command']);base.insert(1,'-I'+str(here));base.insert(1,'-I'+str(src))
 for flag in ('-MQ','-MF'):
  i=base.index(flag);del base[i:i+2]
 base.remove('-MD')
 with tempfile.TemporaryDirectory(prefix='v0-bitvars-catalog-',dir=build.parent) as tmp:
  objects=[]
  for i,path in enumerate((src/'v0_bitvars_catalog.c',here/'test_v0_bitvars_catalog.c')):
   obj=Path(tmp)/f'{i}.o';cmd=base.copy();cmd[cmd.index('-o')+1]=str(obj);cmd[-1]=str(path);subprocess.run(cmd,cwd=build,check=True);objects.append(str(obj))
  libs=shlex.split(subprocess.check_output(['pkg-config','--libs','glib-2.0','gio-2.0'],text=True));exe=Path(tmp)/'test';subprocess.run(['cc',*objects,str(build/'libqemuutil.a'),*libs,'-lz','-lm','-o',str(exe)],cwd=build,check=True);subprocess.run([str(exe)],check=True)
if __name__=='__main__':main()
