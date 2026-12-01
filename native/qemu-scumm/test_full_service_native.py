#!/usr/bin/env python3
"""Independent full-profile random service protocol, executed by guest owner."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import compose_events3, load_full_view
from full_service_fixtures import RANDOM_CASES
from test_native import QMP, expect, sha256_file


def pending(q): return json.loads(q.get('scumm-full-pending-json'))
def state(q): return json.loads(q.get('scumm-full-state-json'))
def journal(q): return json.loads(q.get('scumm-events3-json'))
def reply(q,value,*,error=False): return q.set('scumm-full-random-reply',json.dumps(value),error=error)
def arch(s): return (s['pc'],s['status'],s['retired'],s['vars'])

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):parser.error('output must be private')
    receipt={'schema':'fdisbull-scumm-full-service-test-receipt-1','binary_sha256':sha256_file(args.qemu),'cases':[]}
    for case in RANDOM_CASES:
        for version in case.versions:
            baseline=None
            for mask,capacity in ((0,128),(1,128),(2,128),(3,128),(3,1)):
                with tempfile.TemporaryDirectory(prefix='scumm-service-') as tmp:
                    root=Path(tmp); path=root/'catalog.json'
                    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
                         'code_sha256':sha256(case.code).hexdigest(),'code_size':len(case.code),'variable_count':128,
                         'cutscene_exit_key':case.cutscene_exit_key,'game_hooks':'none','resources':[]}
                    path.write_text(json.dumps(cat,sort_keys=True)+'\n'); cat_bytes=path.read_bytes()
                    with QMP(args.qemu,version,case.code,10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',capacity)
                        q.run(); before=state(q); request=pending(q)
                        expect((before['pc'],before['status'],before['retired']),
                               (case.request_pc,7,case.prior_retired),'pending leaves instruction unretired')
                        expect((request['schema'],request['pending'],request['kind'],request['view_id'],
                                request['code_sha256'],request['pc'],request['next_pc'],request['destination'],
                                request['upper_bound'],request['reply_queued']),
                               ('fdisbull-scumm-full-pending-1',True,'random_number',before['view_id'],
                                sha256(case.code).hexdigest(),case.request_pc,case.request_next_pc,case.destination,
                                case.maximum,False),'source-bound random request')
                        expect((request['version'],request['dialect'],request['catalog_sha256'],
                                request['resource_sha256'],request['body_offset'],request['body_size']),
                               (version,'classic',sha256(cat_bytes).hexdigest(),sha256(case.code).hexdigest(),0,len(case.code)),
                               'pending catalog and source view identity')
                        assert type(request['epoch']) is int and request['epoch']>=0
                        signed_max=case.maximum if case.maximum<0x80000000 else case.maximum-(1<<32)
                        expect(request['max_signed'],signed_max,'resolved maximum stays signed before uint conversion')
                        before_journal=journal(q)
                        request_rows=[r for r in before_journal['records'] if r['phase']==1]
                        expect(bool(request_rows),bool(mask&2 and capacity>case.prior_retired),'request channel selection')
                        assert all(r['channel']==1 and r['change']['domain']=='service' for r in request_rows)
                        assert not any(r['channel']==0 and r['pc']==case.request_pc for r in before_journal['records'])
                        token={'id':request['id'],'epoch':request['epoch'],'value':case.reply}
                        invalid=[[],{'id':str(request['id']),'epoch':request['epoch'],'value':case.reply},
                                 {'id':request['id'],'epoch':request['epoch'],'value':True},
                                 {'id':request['id'],'epoch':request['epoch'],'value':1.5},
                                 {**token,'epoch':request['epoch']+1},{**token,'value':-1},
                                 {**token,'value':1<<32}]
                        if case.maximum<0xffffffff: invalid.append({**token,'value':case.maximum+1})
                        for malformed in invalid:
                            reply(q,malformed,error=True)
                            expect(arch(state(q)),arch(before),'rejected reply is nonretiring')
                            expect(pending(q),request,'rejected reply leaves request intact')
                        if mask==3 and capacity==128:
                            for next_mask in (2,1,0,3):
                                q.set('scumm-observation-mask',next_mask)
                                expect(pending(q),request,'mode change retains pending request')
                                expect(journal(q)['records'],before_journal['records'],'mode change does not backfill history')
                        if mask==3 and capacity==128:
                            q.set('scumm-observation-clear',True)
                            expect(pending(q),request,'observation clear preserves service request')
                            expect(arch(state(q)),arch(before),'observation clear preserves execution state')
                        reply(q,token); queued=pending(q); expect(queued['reply_queued'],True,'reply queued')
                        expect(arch(state(q)),arch(before),'queue is nonretiring')
                        reply(q,token,error=True)
                        q.run(); done=state(q)
                        expect((done['status'],done['pc'],done['retired'],done['vars'][case.destination]),
                               (3,len(case.code),case.prior_retired+2,case.expected_destination),'service completion')
                        expect(pending(q)['pending'],False,'completed request cleared')
                        reply(q,token,error=True)
                        captured=journal(q); packet=compose_events3(bank=load_full_view(case.code,cat_bytes,done),
                                                                    journal=captured,scene=done)
                        finishes=[r for r in packet['witnesses'] if r['phase']==2 and r['channel']==0]
                        if mask&1 and capacity==128:
                            expect(len(finishes),1,'one completion retirement witness')
                        elif not mask&1: expect(len(finishes),0,'masked completion witness')
                        else: assert len(finishes)<=1, 'duplicate completion witness'
                        final=(done['pc'],done['status'],done['retired'],done['vars'])
                        if baseline is None: baseline=final
                        else: expect(final,baseline,'observer and loss invariance')
                        q.set('scumm-restart',True); reset=state(q)
                        expect((reset['pc'],reset['retired'],pending(q)['pending']),(0,0,False),'restart clears service')
                        reply(q,token,error=True)
                        q.run(); again=pending(q)
                        assert again['pending'] and again['epoch']!=request['epoch'] and again['id']>request['id']
                        reply(q,token,error=True)
                    receipt['cases'].append({'case':case.name,'version':version,'dialect':'classic','mask':mask,
                        'capacity':capacity,'code_sha256':sha256(case.code).hexdigest(),'passed':True,
                        'request_max':case.maximum,'reply':case.reply,'destination_value':case.expected_destination,
                        'prior_retired':case.prior_retired,'protocol':'request-reply-completion-reset',
                        'witness_code_hex':case.code.hex(),
                        'outcome':'executed' if done['status']==3 else 'dependency' if done['status']==6 else 'fault',
                        'status':done['status'],'fault':done['fault'],'retired':done['retired'],
                        'witnesses':packet['witnesses']})
    expect(sha256_file(args.qemu),receipt['binary_sha256'],'binary unchanged during run')
    with args.output.open('x',encoding='utf-8') as out:json.dump(receipt,out,indent=2);out.write('\n')

if __name__=='__main__':main()
