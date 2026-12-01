#!/usr/bin/env python3
"""Compose a scene from CPU parsing, then distinguish two observed paths.

All bytecode is authored. The CPU supplies instruction framing, branch edges,
source identities, execution and state. Python assembles validated facts and
checks independently specified outcomes; it does not interpret bytecode.
The sole guest owner runs this bounded driver.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from events3_composition import load_full_scheduler_views, compose_full_snapshot, compose_events3
from full_actor_composition import compose_full_actors, SceneInputError
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_full_clock_native import tick, slot
from test_full_scheduler_native import make_catalog, start_pass
from test_native import QMP, expect


# Root: call 2; compare variable 40 to 7; true placement (11,22), else
# placement (99,99); stop. Relative branches are authored label distances.
ROOT = bytes.fromhex('4202 482807000700 01010b16 180400 01016363 00')
# Child: sound 7, talk color 5, placement (10,20), bounded random input into
# variable 40, delay 1, talk color 9, stop. No sound playback is asserted.
CHILD = bytes.fromhex('13010701 13010505 01010a14 162809 2efeffff 13010905 00')


def capture(q, path):
    state = json.loads(q.get('scumm-full-state-json'))
    resources = json.loads(q.get('scumm-full-resources-json'))
    actors = json.loads(q.get('scumm-full-actors-json'))
    bank = load_full_scheduler_views(root_code=ROOT, catalog_bytes=path.read_bytes(),
        state=state, resources=resources, root_view_id=1, script_bytes={2: CHILD})
    scene = compose_full_snapshot(code=ROOT, catalog_bytes=path.read_bytes(), state=state,
        objects=None, bank=bank, resources=resources)
    actor_scene = compose_full_actors(code=ROOT, catalog_bytes=path.read_bytes(),
        state=state, actors=actors, bank=bank)
    journal = compose_events3(bank=bank, journal=json.loads(q.get('scumm-events3-json')), scene=state)
    return state, bank, {'state':scene, 'actors':actor_scene, 'journal':journal}


def run_case(binary, reply, mask):
    with tempfile.TemporaryDirectory(prefix='scumm-compose-experiment-') as tmp:
        path, _ = make_catalog(Path(tmp), {1: ROOT, 2: CHILD})
        catalog = json.loads(path.read_bytes()); catalog['actor_context'] = context_rows()
        catalog['actor_context']['ego_var'] = 0
        path.write_text(json.dumps(catalog, sort_keys=True)+'\n')
        with QMP(binary, 2, ROOT, 10, full_catalog=path) as q:
            q.set('scumm-observation-mask', mask); q.set('scumm-observation-capacity', 4096)
            before, bank, initial = capture(q, path)
            graph = read_candidates(q, bank, source=('view', 1))
            expect(q.state()['retired'], 0, 'CPU parsing never executes')
            expect(len(graph['nodes']), 13, 'CPU discovers both branches and the called source')
            expect(graph['qualification']['reachability_proven'], False, 'static graph preserves uncertainty')
            places = {(row['anchor']['id'],row['anchor']['pc']) for row in graph['scene_candidates']
                      if 'actor' in row['effect_domains']}
            expect({(1,8),(1,15),(2,0),(2,4),(2,8),(2,19)} <= places, True,
                   'all parsed actor scene potentials survive composition')
            start_pass(q)
            pending, _, suspended = capture(q, path)
            expect((pending['status'],pending['active_script_id'],pending['pc'],pending['retired']),
                   (7,2,12,4), 'random input suspends child before retirement')
            a = suspended['actors']['actors'][1]
            expect((a['x'],a['y'],a['sound'],a['talk_color']), (10,20,7,5), 'composed suspended state')
            request = json.loads(q.get('scumm-full-pending-json'))
            q.set('scumm-full-random-reply', json.dumps(dict(id=request['id'],epoch=request['epoch'],value=reply)))
            q.run()
            waiting, _, paused = capture(q, path)
            expected_xy = (11,22) if reply == 7 else (99,99)
            a = paused['actors']['actors'][1]
            expect((a['x'],a['y'],a['talk_color']), (*expected_xy,5), 'input selects one observed scene')
            expect((slot(q,2)['status'],slot(q,2)['delay']), (2,1), 'child continuation remains paused')
            old = deepcopy(paused)
            tick(q,1)
            expect((slot(q,2)['status'],slot(q,2)['delay']), (2,0), 'zero delay does not execute scene effects')
            tick(q,1); start_pass(q)
            final, final_bank, complete = capture(q, path)
            a = complete['actors']['actors'][1]
            expect((a['x'],a['y'],a['sound'],a['talk_color']), (*expected_xy,7,9), 'composed final actor state')
            expect(final['vars'][40], reply, 'composed scene retains explicit external input')
            expect(final['retired'], 12 if reply == 7 else 11, 'each completed path retires once')
            rows = complete['journal']['witnesses']
            retired = [row for row in rows if row['channel']==0]
            expect(len(retired), final['retired'] if mask&1 else 0, 'DISASM mask preserves path evidence')
            if mask&1:
                seen = {(row['source']['resource_id'],row['pc']) for row in retired}
                chosen, omitted = (8,15) if reply==7 else (15,8)
                expect((1,chosen) in seen and (1,omitted) not in seen, True,
                       'observed path does not promote the other parsed candidate')
            if mask&2:
                expect(any(row['phase']==4 for row in rows), True, 'clock facts have distinct phase')
            # Exact current snapshot survives absent history, while mixing a
            # stale actor checkpoint with final state must fail.
            stale = json.loads(q.get('scumm-full-actors-json')); stale['retired'] = waiting['retired']
            try:
                compose_full_actors(code=ROOT,catalog_bytes=path.read_bytes(),state=final,actors=stale,bank=final_bank)
            except SceneInputError:
                pass
            else:
                raise AssertionError('mixed actor checkpoints admitted')
            expect(old, paused, 'detached composed packet remains immutable')
            logical = {'actor':a,'variable40':final['vars'][40],'retired':final['retired']}
            return {'reply':reply,'mask':mask,'passed':True,'graph':graph,
                    'initial':initial,'suspended':suspended,'paused':paused,'final':complete,'logical':logical}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu',type=Path,required=True); parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('receipt must remain outside checkout')
    binary_hash = sha256(args.qemu.read_bytes()).hexdigest(); results=[]
    for reply in (7,1):
        baseline = None
        for mask in range(4):
            case = run_case(args.qemu,reply,mask)
            if baseline is None: baseline = case['logical']
            else: expect(case['logical'],baseline,'observation settings preserve composed state')
            results.append(case)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),binary_hash,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump({'schema':'fdisbull-scumm-scene-composition-experiment-1','binary_sha256':binary_hash,
                   'script_sha256':{'1':sha256(ROOT).hexdigest(),'2':sha256(CHILD).hexdigest()},
                   'qualification':{'authored':True,'rendered':False,'whole_game_reachability':False},
                   'cases':results},stream,indent=2); stream.write('\n')
    print('CPU-driven scene composition experiment passed: 8 path/mask contexts')


if __name__ == '__main__':
    main()
