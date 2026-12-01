#!/usr/bin/env python3
"""CPU static getter graph contract; no instruction execution or inference."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file

WRITE={'domain':'variable','access':'write','condition':'query_result','target_operand':0}
ACTOR={'domain':'actor','access':'read','condition':'actor_query','target_operand':1}
OWNER={'domain':'object','access':'read','condition':'object_owner','target_operand':1}
FALLBACK={'domain':'control','access':'read','condition':'zero_object_command_fallback'}
SOUND={'domain':'audio','access':'read','condition':'sound_nonzero'}
SOUND_SOURCE={'domain':'resource','access':'read','condition':'sound_lookup','target_operand':1}
PREP={'domain':'object','access':'read','condition':'object_found'}
OBCD={'domain':'resource','access':'read','condition':'obcd_copy','target_operand':1}

def matrix():
    result=[]
    for version in (1,2):
        result += [(version,'classic','actor_direct',bytes.fromhex('71280100'),['actor','variable'],1,[ACTOR,WRITE]),
                   (version,'classic','actor_variable',bytes.fromhex('f1283200'),['actor','variable'],1,[ACTOR,WRITE]),
                   (version,'classic','elevation_pending',bytes.fromhex('06280100'),['actor','variable'],1,[ACTOR,WRITE]),
                   (version,'classic','owner_direct',bytes.fromhex('1028070000'),['object','variable'],1,[OWNER,WRITE]),
                   (version,'classic','owner_variable',bytes.fromhex('90283200'),['object','variable'],1,[OWNER,WRITE]),
                   (version,'classic','prep',bytes.fromhex('6c28070000'),['object','resource','variable'],1,[PREP,OBCD,WRITE]),
                   (version,'nes','prep_nes',bytes.fromhex('6c28070000'),['object','resource','variable'],1,[PREP,OBCD,WRITE])]
    for version in (0,1,2):
        result += [(version,'classic','sound_zero',bytes.fromhex('7c280000'),['variable'],0,[WRITE]),
                   (version,'classic','sound_direct',bytes.fromhex('7c280100'),['audio','resource','variable'],1,[SOUND,SOUND_SOURCE,WRITE]),
                   (version,'classic','sound_variable',bytes.fromhex('fc283200'),['audio','resource','variable'],1,[SOUND,SOUND_SOURCE,WRITE])]
    result += [(0,'classic','owner_v0_nonzero',bytes.fromhex('73280100'),['object','variable'],1,[OWNER,WRITE]),
               (0,'classic','owner_v0_zero',bytes.fromhex('73280000'),['object','control','variable'],1,[OWNER,FALLBACK,WRITE]),
               (0,'classic','owner_v0_variable',bytes.fromhex('f3283200'),['object','control','variable'],1,[OWNER,FALLBACK,WRITE])]
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);rows=[]
    for version,dialect,name,code,domains,subject,details in matrix():
        with tempfile.TemporaryDirectory(prefix='scumm-getter-graph-') as tmp:
            cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':dialect,'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');raw=path.read_bytes()
            with QMP(a.qemu,version,code,8,full_catalog=path) as q:
                state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state);graph=read_candidates(q,bank)
                expect((state['pc'],state['retired']),(0,0),'static-only checkpoint')
                insn=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==0)
                expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand'],insn['effect_details']),(domains,'write',subject,details),name+' getter facts')
                candidates=[c for c in graph['scene_candidates'] if c['anchor']['pc']==0]
                if any(d in ('actor','object','resource','audio','control') for d in domains):
                    expect(len(candidates),1,name+' scene candidate')
                    expect((candidates[0]['effect_domains'],candidates[0]['effect_access'],candidates[0]['effect_details']),(domains,'write',details),name+' candidate facts')
                if name=='sound_zero':expect(candidates,[],'fixed-zero sound has no scene anchor')
                if name=='elevation_pending':expect(insn['execution_support'],'context_required','elevation requires actor context')
                rows.append(dict(case=name,version=version,dialect=dialect,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),domains=domains,details=details,passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-getter-graph-native-1',binary_sha256=binary,cases=rows,qualification='CPU static potentials only; no guest execution or retirement evidence'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
