"""Strict exact-binary v0 bitvars receipt import regression tests.

Actual private authored receipts are optional test inputs and are never copied
into the repository. Set FDISBULL_V0_BITVARS_VERIFICATION to their directory.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from full_runtime_coverage import build_ledger
from v0_bitvars_coverage import BINARY_SHA256, _digest


def _verification_dir():
    configured=os.environ.get('FDISBULL_V0_BITVARS_VERIFICATION')
    if configured:
        return Path(configured)
    candidate=HERE.parents[2]/'verification'/'object-verification'
    return candidate


class V0BitvarsReceiptCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verification=_verification_dir()
        names=('v0box2-bitvars-native.json','v0box3-bitvars-branch.json')
        if not all((cls.verification/name).is_file() for name in names):
            raise unittest.SkipTest('private actual v0 bitvars receipts are not mounted')
        cls.receipts=[json.loads((cls.verification/name).read_text()) for name in names]
        cls.audit=(cls.verification/'opcode-audit'/'opcode-coverage-768.json').read_bytes()
        cls.registry=(cls.verification/'opcode-audit'/'handler-registry.json').read_bytes()

    def run_ledger(self, receipts):
        return build_ledger(self.audit,self.registry,receipts,binary_sha256=BINARY_SHA256,witness_only=True)

    def test_00_clean_actual_receipts_import_before_forgery_checks(self):
        matrix,branch=self.receipts
        self.assertEqual((matrix['schema'],len(matrix['cases'])),('fdisbull-v0-bitvars-native-1',96))
        self.assertEqual((branch['schema'],len(branch['cases'])),('fdisbull-v0-bitvars-branch-native-1',8))
        ledger=self.run_ledger(self.receipts)
        summary=ledger['summary']
        self.assertEqual(summary['witness_retirements'],224)
        self.assertEqual(summary['witness_state_tested_contexts'],76)
        self.assertEqual(summary['witness_diagnostic_contexts'],28)
        credited=[(row['version'],row['opcode'],mask,label)
            for row in ledger['rows']
            for mask,cell in row['dialects']['classic'].items()
            for label in cell['observed_cases'] if label.startswith('fdisbull-v0-bitvars')]
        self.assertEqual(len(credited),112)
        self.assertTrue(all(version==0 and mask in ('1','3') for version,_,mask,_ in credited))

    def test_actual_matrix_receipt_rejects_bound_field_mutations(self):
        base=deepcopy(self.receipts[0])
        alias1=next(c for c in base['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)
        alias3=next(c for c in base['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)
        def reject(name, mutate):
            bad=deepcopy(base);mutate(bad)
            with self.subTest(forger=name),self.assertRaises(ValueError):self.run_ledger([bad])
        reject('code bytes',lambda r:r['cases'][0].update(code_hex='00'))
        reject('version bool alias',lambda r:r['cases'][0].__setitem__('version',False))
        reject('catalog identity',lambda r:r['cases'][0].update(catalog_sha256='0'*64))
        reject('decoded args',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)['witnesses'][0]['decoded']['args'][1].__setitem__(1,2))
        reject('resolved operands',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)['witnesses'][0]['resolved_signed'].__setitem__(1,2))
        reject('SCENE before value',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['witnesses'].__getitem__(4)['change'].__setitem__('before',3))
        reject('JSON bool masquerading as mask',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)['witnesses'][0].__setitem__('selected_mask',True))
        def drop_tamper(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)
            c['observation']['dropped'][0]=1;c['observation']['eligible'][0]+=1
        reject('reconciled but lossy observation',drop_tamper)
        def vector_rehash(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)
            bits=c['bitvars'];bits['values'][1]=129
            bits['bitvars_sha256']=_digest(bits['values'],bits['bitvars_epoch'],bits['bitvars_generation'],bits['catalog_sha256'])
            c['state']['bitvars_sha256']=bits['bitvars_sha256']
        reject('rehash forged vector',vector_rehash)
        def reset_counter(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)
            packet=c['reset_receipts'][0]['bitvars'];packet['bitvars_generation']+=1
        reject('reset generation',reset_counter)
        reject('control generation',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)['witnesses'][0].__setitem__('generation',5))
        reject('tick',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==1)['witnesses'][0].__setitem__('tick',123))
        reject('missing matrix context',lambda r:r['cases'].pop())
        def scene_row(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)
            return next(w for w in c['witnesses'] if w['channel']==1)
        def disasm_setter_row(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)
            return next(w for w in c['witnesses'] if w['channel']==0 and w['pc']==9)
        reject('SCENE channel decoded operands',lambda r:scene_row(r)['decoded']['args'][1].__setitem__(1,222))
        reject('SCENE total bool alias',lambda r:scene_row(r).__setitem__('scene_total',True))
        reject('SCENE ordinal bool alias',lambda r:scene_row(r).__setitem__('scene_ordinal',False))
        reject('SCENE staged bool alias',lambda r:scene_row(r).__setitem__('scene_staged',True))
        reject('SCENE stored bool alias',lambda r:scene_row(r).__setitem__('scene_stored',True))
        reject('SCENE truncated integer alias',lambda r:scene_row(r).__setitem__('scene_truncated',0))
        reject('DISASM setter total bool alias',lambda r:disasm_setter_row(r).__setitem__('scene_total',True))
        reject('SCENE phase bool alias',lambda r:scene_row(r).__setitem__('phase',False))
        reject('SCENE slot bool alias',lambda r:scene_row(r).__setitem__('slot',False))
        reject('SCENE retired frontier',lambda r:scene_row(r).__setitem__('retired',999))
        reject('SCENE source resource identity',lambda r:scene_row(r)['source'].__setitem__('resource_id',7))
        reject('observation epoch',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['observation'].__setitem__('epoch',999))
        reject('observation control generation',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['observation'].__setitem__('control_generation',999))
        reject('reset observation bool count',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['reset_receipts'][0]['observation']['stored'].__setitem__(0,False))
        reject('reset replay scene decoded operands',lambda r:next(w for w in next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['reset_receipts'][0]['replay_witnesses'] if w['channel']==1)['decoded']['args'][1].__setitem__(1,222))
        def replay_scene_row(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)
            return next(w for w in c['reset_receipts'][0]['replay_witnesses'] if w['channel']==1)
        def replay_disasm_setter_row(r):
            c=next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)
            return next(w for w in c['reset_receipts'][0]['replay_witnesses'] if w['channel']==0 and w['pc']==9)
        reject('reset SCENE total bool alias',lambda r:replay_scene_row(r).__setitem__('scene_total',True))
        reject('reset SCENE ordinal bool alias',lambda r:replay_scene_row(r).__setitem__('scene_ordinal',False))
        reject('reset SCENE staged bool alias',lambda r:replay_scene_row(r).__setitem__('scene_staged',True))
        reject('reset SCENE stored bool alias',lambda r:replay_scene_row(r).__setitem__('scene_stored',True))
        reject('reset SCENE truncated integer alias',lambda r:replay_scene_row(r).__setitem__('scene_truncated',0))
        reject('reset DISASM setter total bool alias',lambda r:replay_disasm_setter_row(r).__setitem__('scene_total',True))
        reject('reset replay observation bool count',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['reset_receipts'][0]['replay_observation']['stored'].__setitem__(1,False))
        reject('static graph instruction',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['graph']['nodes'][0]['instruction'].__setitem__('opcode',255))
        reject('static graph candidates',lambda r:next(c for c in r['cases'] if c['case']=='alias' and c['opcode']==29 and c['mask']==3)['graph'].__setitem__('scene_candidates',[]))

    def test_actual_branch_receipt_rejects_frontier_forgery(self):
        branch=deepcopy(self.receipts[1])
        def mutate(r):
            c=next(c for c in r['cases'] if c['branch_value']==1 and c['mask']==1)
            row=next(w for w in c['witnesses'] if w['channel']==0 and w['pc']==3)
            row['decoded']['branch']=10
            row['next_pc']=10
            row['transfer']['active_pc']=10
        mutate(branch)
        with self.assertRaises(ValueError):self.run_ledger([branch])


if __name__=='__main__':
    unittest.main()
