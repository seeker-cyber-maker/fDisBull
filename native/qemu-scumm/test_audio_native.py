#!/usr/bin/env python3
"""Independent headless logical audio fixtures; guest owner executes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from audio_composition import compose_audio
from events3_composition import load_full_view,compose_events3
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file

def move(index,value):return bytes((0x1a,index))+int(value&65535).to_bytes(2,'little')
def add(index,value):return bytes((0x5a,index))+int(value&65535).to_bytes(2,'little')
def build(base,version,name):
    init=[move(14,9),move(17,11),move(23,12),move(37,13)]
    operations={
      'start_sound':[bytes.fromhex('1c07')],
      'start_music':[bytes.fromhex('0207')],
      'queue_precedence':[move(40,300),bytes.fromhex('9c28fc3228')],
      'wide_queue':[move(40,32767),add(40,2),bytes.fromhex('9c28fc3228')],
      'stop_cancel':[bytes.fromhex('1c013c017c3201')],
      'stop_all':[bytes.fromhex('1c011c02207c3202')],
      'zero_query':[bytes.fromhex('7c3200')],
      'direct_key':[bytes.fromhex('1c04')],
      'timer_key':[bytes.fromhex('1c04')],
      'ordinary_key':[move(37,4),bytes.fromhex('1c04')],
      'zero_without_context':[bytes.fromhex('7c3200')],
      'zero_bad_destination':[bytes.fromhex('7cff00')],
      'missing_context':[bytes.fromhex('1c01')],
      'queue_full':[bytes.fromhex('1c01')],
      'stop_zero_stale':[bytes.fromhex('3c00')],
      'stop_wide_mismatch':[move(40,32767),add(40,2),bytes.fromhex('9c28bc28')],
      'stop_signed_match':[move(40,32767),add(40,2),bytes.fromhex('9c28'),move(40,-32767),bytes.fromhex('bc28')],
      'negative_wide':[move(40,-32768),add(40,-32767),bytes.fromhex('fc3228')],
      'queue_signed_query':[move(40,32767),add(40,2),bytes.fromhex('9c28'),move(40,-32767),bytes.fromhex('fc3228')],
    }
    code=b''.join(init+operations[name])+b'\x00'
    row={'sound':0,'offset':0,'channel':0,'flags':0,'freq':0,'pan':0,'volume':0}
    audio={'queue_pos':0,'last_sound':0,'cd_sound':0,'music_timer':0,'replacement_start':0,'external_uncertain':False,'queue':[deepcopy(row) for _ in range(10)]}
    if name=='queue_full':
        audio['queue_pos']=10
        for i,entry in enumerate(audio['queue']): entry['sound']=i+1
    if name=='stop_zero_stale':
        audio['queue_pos']=1;audio['queue'][0]['sound']=7
        audio['queue'][8].update(offset=456,channel=3,flags=4,freq=5,pan=6,volume=7)
    tables={k:{'count':3 if k=='sound' else 0,'bounds_known':True,'entries_complete':True,'rows':[]} for k in ('costume','room','script','sound')}
    tables['sound']['rows']=[{'id':i,'backing':'no_offset','size':0,'initial_resident':False,'initial_locked':False} for i in range(3)]
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),
      'code_size':len(code),'variable_count':128,'cutscene_exit_key':37 if name in ('direct_key','ordinary_key') else 17 if name=='timer_key' else -1,'game_hooks':'none','resources':[], 'audio_context':audio,
      'resource_context':{'schema':'fdisbull-scumm-full-resources-1','game':'other','tables':tables,'script_aliases':[]}}
    if name in ('zero_without_context','zero_bad_destination','missing_context'):cat.pop('audio_context')
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code

def capture(q,path,code):
    data=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,data,state)
    bank,resources=bind_resource_context(catalog_bytes=data,state=state,bank=bank,wrapper=json.loads(q.get('scumm-full-resource-context-json')))
    audio=compose_audio(catalog_bytes=data,state=state,audio=json.loads(q.get('scumm-full-audio-json')),bank=bank) if 'audio_context' in json.loads(data) else None
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,{'audio':audio['audio'] if audio else None,'resources':resources['resources'],'journal':journal}

def logical(packet):
    a=packet['audio'];
    if a is None:return None
    return {k:deepcopy(a[k]) for k in ('queue_pos','queue','last_sound','cd_sound','music_timer','replacement_start','external_uncertain')}

def alias_cases(args, binary):
    """Pinned table aliases, each independently retired under all masks."""
    out=[]
    for version in (0,1,2):
        starts=(0x1c,0x5c,0x9c,0xdc) if version==0 else (0x1c,0x9c)
        music=(0x02,) if version==0 else (0x02,0x82)
        cases=[('start',op) for op in starts]+[('music',op) for op in music]+[('stop',op) for op in (0x3c,0xbc)]+[('query',op) for op in (0x7c,0xfc)]+[('stop_all',0x20)]
        for kind,opcode in cases:
            baseline=None
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-audio-alias-') as tmp:
                    base=Path(tmp);path,_=build(base,version,'zero_query')
                    cat=json.loads(path.read_bytes())
                    # v0's direct MOVE operand is a byte; v1/v2 use a word.
                    setup=bytes.fromhex('1a2807') if version==0 else move(40,7)
                    prefix=bytes.fromhex('1c07') if kind in ('stop','query','stop_all') else b''
                    operand=40 if opcode&0x80 else 7
                    instruction=bytes((opcode,50,operand)) if kind=='query' else bytes((opcode,)) if kind=='stop_all' else bytes((opcode,operand))
                    pc=len(setup)+len(prefix);code=setup+prefix+instruction+b'\x00'
                    cat['code_sha256']=sha256(code).hexdigest();cat['code_size']=len(code)
                    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
                    with QMP(args.qemu,version,code,30,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                        _,bank,before=capture(q,path,code);graph=read_candidates(q,bank)
                        node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
                        expect(node['opcode'],opcode,'exact CPU alias')
                        q.run();state,_,after=capture(q,path,code);audio=after['audio']
                        retired=4 if prefix else 3
                        expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),retired),'alias terminal state')
                        expect(state['vars'][40],7,'alias variable source')
                        if kind in ('start','music'):
                            expect((audio['queue_pos'],audio['queue'][0]['sound'],audio['last_sound']),(1,7,7),'alias queues sound')
                        elif kind=='query':expect((audio['queue'][0]['sound'],state['vars'][50]),(7,1),'query sees queue')
                        elif kind=='stop':expect((audio['queue_pos'],audio['queue'][0]['sound']),(1,0),'stop clears queued entry')
                        else:expect((audio['queue_pos'],audio['last_sound']),(0,0),'stop all resets queue')
                        journal=after['journal'];expect((journal['observation']['exhausted'],journal['observation']['dropped']),(False,[0,0]),'alias observer')
                        rows=[r for r in journal['witnesses'] if r['channel']==0]
                        expect(len(rows),retired if mask&1 else 0,'alias retirement count')
                        if mask&1:
                            row=next(r for r in rows if r['pc']==pc)
                            expect((row['opcode'],row['bytes']),(opcode,instruction.hex()),'exact alias witness')
                            if kind in ('start','music'):
                                indices=[] if version==0 else [17,37] if kind=='start' else [37]
                                expect([w['index'] for w in row['implicit_writes']],indices,'version-specific implicit globals')
                        if mask&2 and version==0:
                            scene=[r['change'] for r in journal['witnesses'] if r['channel']==1 and r['pc']==pc and r['change']['domain']=='audio']
                            expect(any(c['field'] in (13,14) for c in scene),False,'v0 has no audio global changes')
                        current=logical(after)
                        if baseline is None:baseline=deepcopy(current)
                        else:expect(current,baseline,'alias mask invariance')
                        witnesses=deepcopy(journal['witnesses'])
                        for reset in ('software','system'):
                            if reset=='software':q.set('scumm-restart',True)
                            else:q.reset()
                            _,_,restored=capture(q,path,code);expect(logical(restored),logical(before),reset+' alias reset')
                            q.run();replayed,_,packet=capture(q,path,code)
                            expect((replayed['status'],replayed['fault'],replayed['pc'],replayed['retired']),(3,0,len(code),retired),reset+' alias replay')
                            expect(logical(packet),current,reset+' alias replay state')
                    out.append({'case':'alias_'+kind,'version':version,'dialect':'classic','mask':mask,'opcode':opcode,'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'audio':current,'witnesses':witnesses,'outcome':'executed','passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged after aliases')
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);results=[]
    for version in (1,2):
      for name in ('start_sound','start_music','queue_precedence','wide_queue','stop_cancel','stop_all','zero_query','direct_key','timer_key','ordinary_key','zero_without_context','zero_bad_destination','missing_context','queue_full','stop_zero_stale','stop_wide_mismatch','stop_signed_match','negative_wide','queue_signed_query'):
        baseline=None
        for mask in range(4):
          with tempfile.TemporaryDirectory(prefix='scumm-audio-') as tmp:
            path,code=build(Path(tmp),version,name)
            with QMP(args.qemu,version,code,30,full_catalog=path) as q:
                q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                _,bank,before=capture(q,path,code);graph=read_candidates(q,bank)
                if name in ('start_sound','start_music','direct_key','timer_key','zero_query','zero_without_context'):
                    node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==16)
                    if name in ('start_sound','start_music','direct_key','timer_key'):
                        expect((node['effect_domains'],node['effect_access'],node['subject_operand']),(['audio','variable'],'write',0),'CPU audio start metadata')
                        expect(node['effect_details'],[{'domain':'audio','access':'write','condition':'queue_admitted'},{'domain':'variable','access':'write','condition':'audio_globals_bound'}],'CPU audio start effects')
                    else:
                        expect((node['effect_domains'],node['effect_access'],node['subject_operand']),(['variable'],'write',0),'CPU fixed-zero audio query metadata')
                        expect(node['effect_details'],[{'domain':'variable','access':'write','condition':'query_result','target_operand':0}],'CPU fixed-zero audio query effects')
                        expect(any(c['anchor']['pc']==16 for c in graph['scene_candidates']),False,'fixed-zero query is not a scene candidate')
                if name in ('queue_precedence','wide_queue'):
                    query=next(n['instruction'] for n in graph['nodes'] if n['instruction']['opcode']==0xfc)
                    expect((query['effect_domains'],query['effect_access'],query['subject_operand']),(['audio','resource','variable'],'write',1),'CPU variable audio query metadata')
                    expect(query['effect_details'],[{'domain':'audio','access':'read','condition':'sound_nonzero'},{'domain':'resource','access':'read','condition':'sound_lookup','target_operand':1},{'domain':'variable','access':'write','condition':'query_result','target_operand':0}],'CPU variable audio query effects')
                q.run();state,bank,after=capture(q,path,code);a=after['audio'];v=state['vars']
                failing={'zero_bad_destination':(5,5),'missing_context':(6,0),'queue_full':(5,14)}
                status,fault=failing.get(name,(3,0));terminal_pc=16 if name in failing else len(code)
                expected_retired=4 if name in failing else {'start_sound':6,'start_music':6,'queue_precedence':8,'wide_queue':9,'stop_cancel':8,'stop_all':9,'zero_query':6,'direct_key':6,'timer_key':6,'ordinary_key':7,'zero_without_context':6,'stop_zero_stale':6,'stop_wide_mismatch':9,'stop_signed_match':10,'negative_wide':8,'queue_signed_query':10}[name]
                expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,terminal_pc,expected_retired),'terminal audio state')
                if name=='missing_context':expect(state['blocked_reason'],'audio_context_required','missing audio dependency')
                if name in failing:
                    expect(logical(after),logical(before),'failure keeps audio state')
                    expect(after['resources'],before['resources'],'failure keeps resources')
                    expect([v[i] for i in (14,17,23,37)], [9,11,12,13], 'failure preserves initialized globals')
                    expect(v[50],0,'failed instruction leaves result destination')
                timer,last=17,37;other_timer,other_last=14,23
                expect((v[other_timer],v[other_last]),(9,12),'other version bindings untouched')
                if name=='start_sound':expect((v[timer],v[last],a['queue_pos'],a['queue'][0]['sound'],a['last_sound']),(0,7,1,7,7),'start sound')
                if name=='start_music':expect((v[timer],v[last],a['queue_pos'],a['queue'][0]['sound']),(11,7,1,7),'start music preserves timer')
                if name=='queue_precedence':expect((v[40],v[50],a['queue'][0]['sound'],v[last]),(300,1,300,300),'queued before resource range')
                if name=='wide_queue':expect((v[40],v[50],a['queue'][0]['sound'],v[last]),(32769,0,-32767,32769),'full ID versus signed16 queue')
                if name=='stop_cancel':expect((v[50],a['queue_pos'],a['queue'][0]['sound'],a['last_sound']),(0,1,0,1),'stop clears matching queued sound')
                if name=='stop_all':expect((v[50],a['queue_pos'],a['last_sound'],v[last]),(0,0,0,2),'stop music clears queue but preserves variable')
                if name in ('direct_key','timer_key','ordinary_key'):expect((v[timer],v[last],a['queue'][0]['sound']),(0,4,4),'direct write bypasses cutscene remap')
                if name in ('zero_query','zero_without_context'):expect((v[50],),(0,),'zero query without device')
                if name=='stop_zero_stale':expect((a['queue'][0]['sound'],a['queue'][8]),(7,{'sound':0,'offset':0,'channel':0,'flags':0,'freq':0,'pan':0,'volume':0}),'stop zero clears stale matching slots')
                if name=='stop_wide_mismatch':expect(a['queue'][0]['sound'],-32767,'full-width stop does not narrow')
                if name=='stop_signed_match':expect(a['queue'][0]['sound'],0,'signed16 stop matches')
                if name=='queue_signed_query':expect((v[40],v[50],a['queue'][0]['sound']),(-32767,1,-32767),'signed queue query precedes resource lookup')
                if name=='negative_wide':expect((v[40],v[50]),(-65535,0),'wrapped negative query')
                if name=='zero_query':expect((v[50],a['queue_pos']),(0,0),'zero query')
                if a is not None:expect(a['external_uncertain'],False,'absent-device adapter remains certain')
                expect(after['journal']['observation']['exhausted'],False,'observer valid');expect(after['journal']['observation']['dropped'],[0,0],'no observer loss')
                disasm=[r for r in after['journal']['witnesses'] if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'retirement journal')
                if mask&1 and name in ('queue_precedence','wide_queue'):
                    qrow=next(r for r in disasm if r['opcode']==0xfc);expect(qrow['resolved_signed'][1],v[40],'full-width query operand')
                if name in failing:expect(all(row['pc']!=terminal_pc for row in disasm),True,'failed instruction never retires')
                if mask&2 and name in ('start_sound','direct_key','timer_key'):
                    changes=[r['change'] for r in after['journal']['witnesses'] if r['channel']==1 and r['pc']==16 and r['change']['domain']=='audio']
                    expect([c['field'] for c in changes],[13,14,2,3,1],'source-ordered timer, last-sound and queue changes')
                    expect([c['subject'] for c in changes],[timer,last,0,0,0],'audio witness subjects')
                if mask&1 and name=='ordinary_key':
                    move_row=next(r for r in disasm if r['pc']==16);sound_row=next(r for r in disasm if r['pc']==20)
                    expect((move_row['destination'],move_row['destination_after']),(37,27),'ordinary MOVE remaps key 4')
                    expect(sound_row['implicit_writes'][-1],{'index':37,'before':27,'after':4},'startSound bypasses remapping')
                if mask&1:
                    for row in disasm:
                        if row['opcode'] in (0x1c,0x9c,0x02):
                            expected=[{'index':last,'before':row['implicit_writes'][-1]['before'],'after':row['resolved_signed'][0]}]
                            if row['opcode']!=0x02:expected.insert(0,{'index':timer,'before':row['implicit_writes'][0]['before'],'after':0})
                            expect(row['implicit_writes'],expected,'ordered direct variable writes')
                current=logical(after)
                if baseline is None:baseline=current
                else:expect(current,baseline,'mask invariant audio state')
                witnesses=deepcopy(after['journal']['witnesses'])
                for reset in ('software','system'):
                    if reset=='software':q.set('scumm-restart',True)
                    else:q.reset()
                    _,_,restored=capture(q,path,code);expect(logical(restored),logical(before),reset+' reset')
                    q.run()
                    replay_state,_,replayed=capture(q,path,code);expect(logical(replayed),current,reset+' replay')
                    expect((replay_state['status'],replay_state['fault'],replay_state['pc'],replay_state['retired']),(status,fault,terminal_pc,expected_retired),reset+' replay terminal')
            results.append({'case':name,'version':version,'dialect':'classic','mask':mask,'code_hex':code.hex(),
              'code_sha256':sha256(code).hexdigest(),'status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'vars':v,'audio':current,'outcome':'dependency' if name=='missing_context' else 'fault' if name in failing else 'executed','witnesses':witnesses,'passed':True})
    results.extend(alias_cases(args,binary))
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:json.dump({'schema':'fdisbull-audio-native-1','binary_sha256':binary,'cases':results},out,indent=2);out.write('\n')
if __name__=='__main__':main()
