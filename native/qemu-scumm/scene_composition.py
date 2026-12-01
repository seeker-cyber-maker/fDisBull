#!/usr/bin/env python3
"""Compose bounded SCUMM candidates and observed scenes from native CPU facts.

No guest is launched here and no instruction semantics are reimplemented.
The caller owns a stopped QMP session and supplies immutable admitted resources.
Output is evidence, not a rendered scene or proof of original-engine reachability.
SPDX-License-Identifier: GPL-2.0-or-later
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from processor_scene import (SceneInputError, _decoded, _extent, _observation,
                             _actor, _verb, _control, _resource, _scene_change, build_scene_packet)

SCHEMA = 'fdisbull-scumm-composed-scene-1'
CANDIDATES_SCHEMA = 'fdisbull-scumm-native-candidates-1'
SCENE_SCHEMA = 'fdisbull-scumm-multiglobal-scene-1'
EVENT_SCHEMA = 'fdisbull-scumm-multiglobal-events-1'
DECODE_SCHEMA = 'fdisbull-scumm-source-decode-1'


def _need(condition, text):
    if not condition:
        raise SceneInputError(text)


def _digest(data): return sha256(data).hexdigest()


def _json_digest(data):
    try: return _digest(json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())
    except (ValueError, TypeError, RecursionError) as exc: raise SceneInputError('invalid JSON capture') from exc


def load_raw_source(code, version):
    """Bind an exact raw active source for the legacy v0/v1/v2 profile."""
    _need(type(code) is bytes and 1<=len(code)<=65536 and type(version) is int and version in (0,1,2), 'invalid raw source')
    return {'version':version, 'raw':True, 'root_script':0, 'manifest_sha256':'', 'receipt_sha256':'',
            'sources':{('active',0):{'code':code, 'resource_sha256':''}}, 'resources':{}}


def load_source_bank(manifest_path: Path, receipt_path: Path):
    """Admit exact source bytes by manifest/receipt hashes; do not emit bytes.

    Paths must be contained in the manifest directory. Receipt identity establishes
    consistency with the supplied bank, not authenticity of the original target.
    """
    manifest_path = Path(manifest_path).resolve(strict=True)
    base = manifest_path.parent
    raw = manifest_path.read_bytes(); manifest = json.loads(raw)
    receipt = Path(receipt_path).read_bytes()
    _need(manifest.get('schema') == 'fdisbull-scumm-v2-resources-1', 'unsupported manifest')
    _need(manifest.get('profile')=='amiga-v2-isolated', 'unsupported manifest profile')
    _need(manifest.get('source_receipt_sha256') == _digest(receipt), 'receipt identity mismatch')
    types=('costume','room','script','sound'); counts=manifest.get('counts'); rows=manifest.get('resources')
    _need(type(counts) is dict and all(type(counts.get(k)) is int and 0<=counts[k]<=256 for k in types),
          'invalid resource counts')
    _need(type(rows) is list and len(rows)<=1024, 'invalid resource list')
    root=manifest.get('script_id')
    _need(type(root) is int and 1<=root<counts['script'], 'invalid root script')
    sources = {}; resources = {}; total=0
    for row in rows:
        _need(type(row) is dict and type(row.get('path')) is str, 'invalid resource row')
        kind,ident,size=row.get('type'),row.get('id'),row.get('size')
        _need(kind in types and type(ident) is int and 0<=ident<counts[kind] and
              type(size) is int and 4<=size<=65535, 'invalid resource type, ID or size')
        total+=size; _need(total<=64*1024*1024, 'resource bank exceeds 64 MiB')
        relative=row['path']; parts=relative.split('/')
        _need(relative and not relative.startswith('/') and all(x not in ('','.','..') for x in parts)
              and '\x00' not in relative, 'invalid relative resource path')
        cursor=base
        for part in parts:
            cursor=cursor/part
            _need(not cursor.is_symlink(), 'resource path contains symlink')
        path = (base / row['path']).resolve(strict=True)
        _need(path.is_relative_to(base) and path.is_file(), 'resource path escapes bank')
        _need(path.stat().st_size==size, 'resource file size mismatch')
        data = path.read_bytes()
        _need(len(data) == row.get('size') and _digest(data) == row.get('sha256'), 'resource bytes mismatch')
        _need(int.from_bytes(data[:2],'little')==size, 'resource size header mismatch')
        key = (row.get('type'), row.get('id'))
        _need(key not in resources and type(key[1]) is int and 0 <= key[1] <= 255, 'duplicate/invalid resource')
        resources[key] = {'size':len(data), 'sha256':_digest(data), 'bytes':data}
        if key[0] == 'script' and len(data)>4:
            sources[('global_script', key[1])] = {'code':data[4:], 'resource_sha256':_digest(data)}
        elif key[0] == 'room' and len(data)>=28:
            offset = int.from_bytes(data[26:28], 'little')
            if 28 <= offset < len(data):
                sources[('room_entry', key[1])] = {'code':data[offset:], 'resource_sha256':_digest(data),
                                                    'body_offset':offset}
    _need(('global_script', root) in sources and _digest(sources[('global_script',root)]['code']) == manifest.get('code_sha256'),
          'manifest root code mismatch')
    return {'manifest_sha256':_digest(raw), 'receipt_sha256':_digest(receipt), 'root_script':root,
            'sources':sources, 'resources':resources}


def _identity(source, bank, *, event=False):
    _need(type(source) is dict, 'source must be an object')
    if bank.get('raw'):
        code=bank['sources'][('active',0)]['code']
        _need(source.get('version')==bank['version'] and source.get('profile')=='none' and
              source.get('code_sha256')==_digest(code) and source.get('code_size')==len(code) and
              source.get('script_id')==0 and source.get('manifest_sha256')=='' and
              source.get('source_receipt_sha256')=='', 'raw capture source mismatch')
        return ('active',0),code
    kind = source.get('source_kind', 'global_script')
    ident = source.get('room_id') if kind == 'room_entry' else source.get('script_id')
    key = (kind, ident)
    _need(kind in ('global_script','room_entry') and key in bank['sources'], 'unadmitted instruction source')
    item = bank['sources'][key]; code = item['code']
    _need(source.get('code_sha256') == _digest(code), 'source code hash mismatch')
    if kind == 'room_entry':
        _need(source.get('script_id') == 256 + ident and source.get('room_sha256') == item['resource_sha256']
              and source.get('body_offset') == item['body_offset'], 'room entry source mismatch')
    if not event:
        _need(source.get('version') == 2 and source.get('code_size') == len(code)
              and source.get('profile') == 'amiga-v2-multiglobal'
              and source.get('manifest_sha256') == bank['manifest_sha256']
              and source.get('source_receipt_sha256') == bank['receipt_sha256'], 'capture bank identity mismatch')
    return key, code


def read_candidates(vm, bank, *, source=None, roots=(0,), max_nodes=256, max_edges=512, max_sources=64):
    """Acquire CPU decode facts recursively, without running or interpreting.

    Conditional outcomes and calls stay unresolved; budgets leave explicit
    frontier. The selected admitted source is decoded without switching execution.
    """
    _need(type(max_nodes) is int and 1 <= max_nodes <= 4096 and type(max_edges) is int and 1 <= max_edges <= 8192,
          'invalid graph limits')
    _need(type(max_sources) is int and 1<=max_sources<=256, 'invalid source budget')
    full=bool(bank.get('full'))
    if full:
        before=vm.state(); active=('view',before.get('view_id'))
        _need(before.get('catalog_sha256')==bank.get('catalog_sha256') and active in bank['sources'],
              'full-view checkpoint mismatch')
        before_state=deepcopy(before); before_events=json.loads(vm.get('scumm-events3-json'))
    else:
        before=json.loads(vm.get('scumm-scene-json')); active,_=_identity(before['source'],bank)
        before_state=vm.state(); before_events=json.loads(vm.get('scumm-events-json'))
    initial = active if source is None else tuple(source)
    _need(initial in bank['sources'], 'unadmitted selected source')
    code=bank['sources'][initial]['code']
    vm.set('scumm-decode-limit',1)
    _need(type(roots) in (tuple,list) and roots and len(roots)<=16 and len(set(roots))==len(roots)
          and all(type(pc) is int and 0 <= pc < len(code) for pc in roots), 'invalid roots')
    queue=deque((initial,pc) for pc in roots); visited=set(); seen_sources=set(); nodes=[]; edges=[]; frontier=[]
    initial_source=None
    def loc(key,pc):
        return {'kind':key[0], 'id':key[1], 'code_sha256':_digest(bank['sources'][key]['code']), 'pc':pc}
    while queue:
        key,pc=queue.popleft(); token=(key,pc)
        if token in visited: continue
        if key not in seen_sources and len(seen_sources)>=max_sources:
            frontier.append({'source':loc(key,pc),'reason':'source_budget'}); continue
        if len(visited)>=max_nodes:
            frontier.append({'source':loc(key,pc),'reason':'node_budget'})
            frontier.extend({'source':loc(k,p),'reason':'node_budget'} for k,p in queue if (k,p) not in visited)
            break
        visited.add(token); seen_sources.add(key); code=bank['sources'][key]['code']
        if full:
            vm.set('scumm-full-source-view',key[1])
        else:
            vm.set('scumm-source-kind', {'active':0,'global_script':1,'room_entry':2}[key[0]])
            vm.set('scumm-source-id',key[1])
        vm.set('scumm-source-pc',pc)
        page=json.loads(vm.get('scumm-full-source-decode-json' if full else 'scumm-source-decode-json'))
        expected=bank['sources'][key]; selected=page.get('source',{})
        source_expected={'kind':key[0], 'id':key[1], 'resource_sha256':expected['resource_sha256'],
                         'body_offset':expected.get('body_offset',0 if key[0] in ('active','view') else 4),
                         'body_size':len(code),'code_sha256':_digest(code)}
        if full:
            source_expected.update(resource_kind=expected.get('resource_kind',0),
                                   resource_id=expected.get('resource_id',0),entry_pc=expected.get('entry_pc',0),
                                   object_id=expected.get('object_id',0),entry_id=expected.get('entry_id',0))
        _need(page.get('schema')==('fdisbull-scumm-source-decode-2' if full else DECODE_SCHEMA) and
              page.get('version')==bank.get('version',2) and
              (not full or page.get('dialect')==bank.get('dialect')) and
              selected==source_expected, 'decode page source changed')
        if initial_source is None: initial_source=deepcopy(selected)
        _need(page.get('start_pc')==pc and len(page.get('records',[]))==1, 'invalid native decode page')
        row=page['records'][0]
        _need(row.get('pc')==pc and row.get('opcode')==code[pc], 'decode opcode mismatch')
        if row.get('fault'):
            frontier.append({'source':loc(key,pc),'reason':'native_decode_fault','fault':row['fault']}); continue
        size=row.get('size')
        _need(type(size) is int and 0<size<=len(code)-pc and row.get('next')==pc+size
              and row.get('bytes')==code[pc:pc+size].hex() and type(row.get('args')) is list
              and type(row.get('op')) is str, 'native decode extent mismatch')
        nodes.append({'source':loc(key,pc), 'instruction':deepcopy(row)})
        successors = row.get('successors')
        _need(type(successors) is list, 'native successor facts required')
        if row.get('framing')=='value_dependent':
            alternatives=row.get('frame_alternatives'); selector=row.get('selector_operand')
            _need(type(selector) is int and 0<=selector<len(row['args']) and
                  type(alternatives) is list and len(alternatives)>=2 and len(alternatives)==len(successors),
                  'invalid native framing alternatives')
            conditions=set()
            for alternative,edge in zip(alternatives,successors):
                condition=alternative.get('condition'); alt_size=alternative.get('size'); alt_next=alternative.get('next')
                _need(type(condition) is str and condition not in conditions and type(alt_size) is int and alt_size>0 and
                      alt_next==pc+alt_size and type(alternative.get('fault')) is int and
                      type(alternative.get('in_range')) is bool and alternative['in_range']==(alt_next<len(code)) and
                      edge.get('kind')=='frame_alternative' and edge.get('condition')==condition and
                      edge.get('pc')==alt_next and edge.get('fault')==alternative['fault'] and
                      edge.get('in_range')==alternative['in_range'], 'framing alternative mismatch')
                if alt_size<=len(code)-pc:
                    _need(alternative.get('bytes')==code[pc:pc+alt_size].hex(), 'framing bytes mismatch')
                else:
                    _need(alternative['fault']!=0 and 'bytes' not in alternative, 'truncated framing lacks fault')
                conditions.add(condition)
            frontier.append({'source':loc(key,pc),'reason':'context_dependent_framing',
                             'selector_operand':selector,'alternatives':deepcopy(alternatives)})
        for successor in successors:
            _need(type(successor) is dict and type(successor.get('kind')) is str
                  and (type(successor.get('in_range')) is bool or successor.get('in_range') is None), 'invalid native successor')
            if len(edges)>=max_edges:
                frontier.append({'source':loc(key,pc),'reason':'edge_budget'}); queue.clear(); break
            target=successor.get('pc'); kind=successor['kind']
            _need(target is None or type(target) is int, 'invalid native successor target')
            inside=target is not None and 0 <= target < len(code)
            _need(successor['in_range']==(None if target is None else inside), 'native successor range mismatch')
            edges.append({'from':loc(key,pc), **deepcopy(successor),
                          'qualification':'condition_unknown' if kind in ('true','false','conditional_continue')
                              else 'context_return_assumed' if 'assumed' in kind else 'structural_only'})
            if kind in ('call','replace_context','room_transition'):
                target_id=successor.get('target_id'); target_kind=successor.get('target_kind')
                operand=successor.get('operand')
                _need(type(operand) is list and len(operand)==3 and all(type(x) is int for x in operand)
                      and row['args'] and operand==row['args'][0]
                      and target_kind==('room_entry' if kind=='room_transition' else 'global_script') and
                      (target_id==operand[1] if operand[0]==0 else target_id is None),
                      'native transfer target differs from operand')
                if target_id is None:
                    frontier.append({'source':loc(key,pc),'reason':'dynamic_target','kind':kind})
                elif kind=='room_transition' and target_id>=128:
                    frontier.append({'source':loc(key,pc),'reason':'room_mapper_unresolved','target_id':target_id})
                elif type(target_id) is not int or ((target_kind,target_id) not in bank['sources'] and
                    not (bank.get('scheduler') and target_kind=='global_script' and target_id in bank['script_views'])):
                    frontier.append({'source':loc(key,pc),'reason':'unadmitted_target','kind':kind,
                                     'target_kind':target_kind,'target_id':target_id})
                else:
                    target_key=('view',bank['script_views'][target_id]) if bank.get('scheduler') and target_kind=='global_script' else (target_kind,target_id)
                    queue.append((target_key,0))
            elif kind=='frame_alternative' and successor.get('fault'):
                frontier.append({'source':loc(key,pc),'reason':'framing_fault',
                                 'condition':successor.get('condition'),'fault':successor['fault']})
            elif kind=='frame_alternative' and target==len(code):
                frontier.append({'source':loc(key,pc),'reason':'valid_frame_ends_at_eof',
                                 'condition':successor.get('condition')})
            elif inside and (key,target) not in visited: queue.append((key,target))
            elif target is not None and not inside:
                frontier.append({'source':loc(key,pc),'reason':'out_of_range_successor','target':target})
    after=vm.state() if full else json.loads(vm.get('scumm-scene-json'))
    _need(before==after and before_state==vm.state() and
          before_events==json.loads(vm.get('scumm-events3-json' if full else 'scumm-events-json')),
          'stopped machine or observation changed during decode acquisition')
    # A single bounded structural route illustrates conditions; it is not an
    # exhaustive path set and never claims those conditions are satisfiable.
    def location_key(value): return (value['kind'],value['id'],value['code_sha256'],value['pc'])
    node_map={location_key(n['source']):n['source'] for n in nodes}
    outgoing={}
    for edge in edges: outgoing.setdefault(location_key(edge['from']),[]).append(edge)
    routes={}; route_queue=deque()
    for pc in roots:
        token=location_key(loc(initial,pc))
        if token in node_map: routes[token]=[]; route_queue.append(token)
    while route_queue:
        token=route_queue.popleft()
        for edge in outgoing.get(token,[]):
            kind=edge['kind']; destination=None
            if kind=='frame_alternative' and edge.get('fault'): continue
            if kind in ('call','replace_context','room_transition'):
                key=(edge.get('target_kind'),edge.get('target_id'))
                if bank.get('scheduler') and key[0]=='global_script' and key[1] in bank['script_views']:
                    key=('view',bank['script_views'][key[1]])
                if key in bank['sources'] and not (kind=='room_transition' and key[1]>=128):
                    destination=location_key(loc(key,0))
            elif type(edge.get('pc')) is int and edge.get('in_range'):
                key=(edge['from']['kind'],edge['from']['id'])
                destination=location_key(loc(key,edge['pc']))
            if destination in node_map and destination not in routes:
                condition=[]
                if kind in ('true','false','conditional_continue','frame_alternative') or 'assumed' in kind:
                    condition=[{'source':deepcopy(edge['from']),'edge':kind,
                                **({'condition':edge['condition']} if 'condition' in edge else {})}]
                routes[destination]=routes[token]+condition
                route_queue.append(destination)
    candidates=[]
    for node in nodes:
        insn=node['instruction']; domains=insn.get('effect_domains')
        _need(type(domains) is list and domains and all(x in
              ('actor','object','resource','room','text','verb','control','script','variable','audio','camera','ui','bitvars','geometry','none','unknown')
              for x in domains), 'missing native effect classification')
        subject=insn.get('subject_operand')
        _need(subject is None or (type(subject) is int and 0<=subject<len(insn['args'])),
              'invalid native subject operand')
        access=insn.get('effect_access','unknown')
        _need(access in ('unknown','none','read','write','read_write'), 'invalid native effect access')
        details=insn.get('effect_details',[])
        _need(type(details) is list and len(details)<=16 and all(type(d) is dict and
              set(d) in ({'domain','access','condition'},{'domain','access','condition','target_operand'}) and d['domain'] in domains and
              d['access'] in ('unknown','none','read','write','read_write') and
              type(d['condition']) is str and 0<len(d['condition'])<=128 and
              ('target_operand' not in d or d['target_operand'] is None or
               (type(d['target_operand']) is int and 0<=d['target_operand']<len(insn['args']))) for d in details),
              'invalid native effect details')
        if any(d in ('actor','object','resource','room','text','verb','control','audio','camera','ui','bitvars','geometry') for d in domains):
            candidates.append({'anchor':deepcopy(node['source']), 'effect_domains':deepcopy(domains),
                               'effect_access':access,
                               'effect_details':deepcopy(details),
                               'subject_operand':deepcopy(insn['args'][subject]) if subject is not None else None,
                               'operands':deepcopy(insn['args']),
                               'outgoing':deepcopy(outgoing.get(location_key(node['source']),[])),
                               'one_structural_route_conditions':deepcopy(routes.get(location_key(node['source']))),
                               'conditions':'route is not exhaustive; feasibility and execution not established'})
    return {'schema':CANDIDATES_SCHEMA,'source':initial_source, 'roots':list(roots),
            'nodes':nodes,'edges':edges,'frontier':frontier,
            'scene_candidates':candidates,
            'qualification':{'native_decode':True,'execution_observed':False,'reachability_proven':False,
                             'local_decode_complete':not frontier,'branch_outcomes_known':False,
                             'dialect':bank.get('dialect','classic'),
                             'dialect_source':'source-decode-2' if full else 'source-decode-1 compatibility contract'}}


def compose_legacy(*, code, scene, events=None, decode_pages=(), state=None, assumptions):
    """Compose the established single-source CPU profile using its validator."""
    _need(type(assumptions) is dict, 'explicit input assumptions required')
    packet=build_scene_packet(code=code,scene=scene,events=events,decode_pages=decode_pages)
    variables=None
    if state is not None:
        _need(type(state) is dict and state.get('sha256')==_digest(code) and state.get('size')==len(code)
              and all(state.get(k)==packet['checkpoint'].get(k)
                      for k in ('pc','status','fault','fault_opcode','retired')),
              'legacy state differs from scene checkpoint')
        variables=state.get('vars')
        _need(type(variables) is list and len(variables)==256 and
              all(type(x) is int and 0<=x<=65535 for x in variables), 'invalid variable snapshot')
    actors=[deepcopy(a) for a in packet['actors'] if a['bound'] or a['room'] or a['costume']
            or a['sound'] or a['name']['size']]
    verbs=[deepcopy(v) for v in packet.get('verbs',[]) if v['id'] or v['mode']]
    return {'schema':SCHEMA, 'source':packet['source'], 'checkpoint':packet['checkpoint'],
            'observation':packet['observation'], 'assumptions':deepcopy(assumptions),
            'scaffold':{'room':{'current':packet['control']['current_room']}, 'actors':actors,
                        'verbs':verbs, 'objects':None, 'resources':deepcopy(packet['resources']['entries']),
                        'control':deepcopy(packet['control']), 'variables':deepcopy(variables),
                        'action_bindings':[{'verb_id':v['id'],'slot':v['slot'],'mode':v['mode'],
                                            'key':v['key'],'position':[v['x'],v['y']]} for v in verbs]},
            'actions':{'native_retirements':packet['disassembly']['retirements'],
                       'native_scene_changes':packet['committed_changes']},
            'evidence':packet['evidence'], 'qualification':packet['qualification']}


def compose_observed(*, bank, scene, events, state, room, objects, assumptions):
    """Compose a detached stopped-state packet from native snapshots and journal.

    ``assumptions`` describes the caller's selected input/context, never a claim
    that initial game state is authentic. Journal gaps and masks are retained.
    """
    _need(type(assumptions) is dict, 'explicit input assumptions required')
    _need(type(scene) is dict and scene.get('schema')==SCENE_SCHEMA, 'unsupported multiglobal scene')
    _need(type(events) is dict and events.get('schema')==EVENT_SCHEMA, 'unsupported multiglobal events')
    active, active_code = _identity(scene.get('source'),bank)
    event_active, _ = _identity(events.get('source'),bank)
    _need(active==event_active and events['source']==scene['source'], 'scene/event active source differs')
    checkpoint=scene.get('checkpoint'); obs=scene.get('observation')
    _need(type(checkpoint) is dict and type(obs) is dict and type(state) is dict, 'missing checkpoint')
    _observation(obs,checkpoint['retired'])
    _need(events.get('epoch')==checkpoint.get('trace_epoch') and
          events.get('control_generation')==checkpoint.get('control_generation') and
          events.get('observation')==obs, 'mixed observation checkpoint')
    for k in ('pc','status','fault','fault_opcode','retired'):
        _need(state.get(k)==checkpoint.get(k), 'state and scene checkpoint differ: '+k)
    _need(state.get('sha256')==_digest(active_code) and state.get('size')==len(active_code), 'active CPU source differs')
    _need(type(state.get('vars')) is list and len(state['vars'])==256 and
          all(type(x) is int and 0<=x<=65535 for x in state['vars']), 'invalid variable snapshot')
    resources={}
    _need(type(scene.get('resources')) is dict and type(scene['resources'].get('entries')) is list, 'invalid resource snapshot')
    for row in scene['resources']['entries']:
        _resource(row)
        key=(row.get('type'),row.get('id')); _need(key not in resources, 'duplicate snapshot resource')
        if row.get('available'):
            _need(key in bank['resources'] and row.get('sha256')==bank['resources'][key]['sha256'] and
                  row.get('size')==bank['resources'][key]['size'], 'snapshot resource identity mismatch')
        resources[key]=row
    _need(type(scene.get('actors')) is list and len(scene['actors'])==32, 'invalid actor snapshot')
    _need(type(scene.get('verbs')) is list and type(scene.get('control')) is dict, 'invalid UI snapshot')
    _need(all(a.get('id')==i for i,a in enumerate(scene['actors'])) and
          all(v.get('slot')==i for i,v in enumerate(scene['verbs'])), 'scene slot identity mismatch')
    root_code=bank['sources'][('global_script',bank['root_script'])]['code']
    for row in scene['actors']: _actor(row, root_code)
    for row in scene['verbs']: _verb(row, root_code)
    _control(scene['control'], snapshot=True)
    # Existing native model binds nonempty actor/verb names to the root script.
    for row in scene['actors']+scene['verbs']:
        name=row.get('name'); _need(type(name) is dict, 'missing name span')
        pc,size=name.get('pc'),name.get('size')
        _need(type(pc) is int and type(size) is int and 0<=pc<=len(root_code) and
              0<=size<=len(root_code)-pc, 'invalid name extent')
        _need(name.get('bytes')==root_code[pc:pc+size].hex(), 'name bytes mismatch')
        if size: _need(name.get('script_id')==bank['root_script'] and name.get('code_sha256')==_digest(root_code),
                       'name source mismatch')
    _need(type(room) is dict and type(objects) is dict, 'room/object snapshots required')
    room_asset=None
    if room.get('enabled') and room.get('admitted'):
        key=('room',room.get('target_room'))
        _need(key in bank['resources'] and room.get('target_sha256')==bank['resources'][key]['sha256'],
              'room target source mismatch')
        data=bank['resources'][key]['bytes']
        _need(len(data)>=28, 'short admitted room')
        room_asset={'resource_sha256':bank['resources'][key]['sha256'],
                    'width':int.from_bytes(data[4:6],'little'),
                    'height':int.from_bytes(data[6:8],'little'),
                    'image_offset':int.from_bytes(data[10:12],'little'),
                    'interpretation':'source_header_only'}
    if objects.get('enabled'):
        _need(objects.get('receipt_sha256')==bank['receipt_sha256'], 'object receipt identity mismatch')
        rows=objects.get('objects'); count=objects.get('count')
        _need(type(rows) is list and type(count) is int and len(rows)==count and
              all(type(r) is dict and r.get('id')==i and type(r.get('owner')) is int and
                  type(r.get('state')) is int and 0<=r['owner']<=15 and 0<=r['state']<=15
                  for i,r in enumerate(rows)), 'invalid global object table')
        if room.get('objects_initialized'):
            locals_=room.get('live_objects'); target=('room',room.get('target_room'))
            _need(type(locals_) is list and target in bank['resources'], 'missing room object source')
            data=bank['resources'][target]['bytes']; count_local=data[20]
            _need(len(locals_)==count_local and len(data)>=28+4*count_local, 'room directory count mismatch')
            for index,local in enumerate(locals_):
                ident=local.get('id')
                _need(type(ident) is int and 0<ident<count and
                      local.get('global_owner')==rows[ident]['owner'] and
                      local.get('global_state')==rows[ident]['state'], 'live object state differs from global table')
                obim=int.from_bytes(data[28+2*index:30+2*index],'little')
                obcd=int.from_bytes(data[28+2*count_local+2*index:30+2*count_local+2*index],'little')
                _need(obcd+6<=len(data) and int.from_bytes(data[obcd+4:obcd+6],'little')==ident and
                      local.get('directory_index')==index and local.get('local_slot')==index+1 and
                      local.get('obim_offset')==obim and local.get('obcd_offset')==obcd and
                      local.get('obcd_size')==int.from_bytes(data[obcd:obcd+2],'little') and
                      obcd+local['obcd_size']<=len(data), 'live object directory source mismatch')
    records=events.get('records'); _need(type(records) is list and len(records)==obs['count'], 'event count mismatch')
    last_seq=last_retired=last_generation=0; previous=None
    stored=[0,0]; retirements=[]; changes=[]; recent={}
    known={'actor','default_talk_color','resource','control','verb'}
    for row in records:
        _need(type(row) is dict, 'invalid event'); key,code=_identity(row,bank,event=True)
        pc,size=_extent(row,code); _decoded(row['decoded'],pc,size,code)
        _need(type(row.get('seq')) is int and last_seq<row['seq']<=obs['sequence'], 'event sequence mismatch')
        _need(type(row.get('retired')) is int and last_retired<=row['retired']<=checkpoint['retired'], 'event retirement mismatch')
        _need(type(row.get('control_generation')) is int and last_generation<=row['control_generation']<=checkpoint['control_generation'], 'event generation mismatch')
        _need(type(row.get('next')) is int and 0<=row['next']<=len(code), 'invalid event successor')
        resolved=row.get('resolved'); args=row['decoded']['args']
        _need(type(resolved) is list and len(resolved)==len(args), 'invalid resolved operands')
        for arg,value in zip(args,resolved):
            _need(type(value) is int and 0<=value<=65535 and (arg[0]!=0 or value==arg[1]), 'resolved operand mismatch')
        destination=row.get('destination')
        if destination is not None:
            _need(type(destination) is dict and type(destination.get('index')) is int and
                  0<=destination['index']<=255 and all(type(destination.get(k)) is int and
                  0<=destination[k]<=65535 for k in ('before','after')), 'invalid destination witness')
        branch=row.get('branch_taken'); decoded=row['decoded']
        is_branch=decoded['op']=='jump' or decoded['conditional']==1
        _need((type(branch) is bool if is_branch else branch is None), 'invalid branch result')
        _need(decoded['op']!='jump' or branch is True, 'unconditional jump not taken')
        _need(row['next']==(decoded['branch'] if branch else decoded['next']), 'event successor mismatch')
        if previous is not None and row['retired']==last_retired:
            common=('control_generation','pc','next','opcode','size','bytes','decoded','resolved','destination','branch_taken')
            _need(previous['channel']==0 and row['channel']==1 and row['seq']==last_seq+1 and
                  all(row.get(k)==previous.get(k) for k in common) and
                  _identity(previous,bank,event=True)[0]==key, 'paired event mismatch')
        channel=row.get('channel'); _need(channel in (0,1) and ((channel==0)==(row.get('kind')=='retire')),
                                         'event channel mismatch')
        if channel==1:
            _need(row['kind'] in known, 'unsupported scene event family: '+str(row.get('kind')))
            # Keep exact typed native witnesses, not an inferred rendering. Verify
            # paired retirements when retained together, and replay continuity
            # for actor/verb deltas only when an earlier witness is present.
            kind=row['kind']
            validation_scene=deepcopy(scene)
            validation_scene['source']['profile']='amiga-v2-isolated'
            _scene_change(row,validation_scene,root_code,resources)
            if kind in ('actor','verb'):
                a,b=row.get('before_'+kind),row.get('after_'+kind)
                _need(type(a) is dict and type(b) is dict, 'missing scene delta')
                ident=a.get('id') if kind=='actor' else a.get('slot')
                _need(ident==(b.get('id') if kind=='actor' else b.get('slot')), 'scene delta changes identity')
                subject=(kind,ident)
                if subject in recent and obs['dropped'][1]==0:
                    _need(recent[subject]==a, 'scene delta replay discontinuity')
                recent[subject]=deepcopy(b)
            changes.append(deepcopy(row))
        else: retirements.append(deepcopy(row))
        stored[channel]+=1; last_seq=row['seq']; last_retired=row['retired']
        last_generation=row['control_generation']; previous=row
    _need(stored==obs['stored'], 'stored channel counts mismatch')
    _need(last_seq-len(records)<=sum(obs['dropped']), 'unexplained journal gap')
    # For a lossless SCENE stream the last retained subject delta must reach the
    # stopped model. No continuity claim is made after a cleared journal.
    if obs['dropped'][1]==0:
        for (kind,ident),value in recent.items():
            collection=scene['actors'] if kind=='actor' else scene['verbs']
            _need(type(ident) is int and 0<=ident<len(collection) and collection[ident]==value,
                  'scene delta does not reach stopped snapshot')
    scaffold={'room':{'current':room.get('current_room'), 'target':room.get('target_room'),
                      'phase':room.get('phase'), 'complete':room.get('complete'),
                      'resource_sha256':room.get('target_sha256'),
                      'geometry_initialized':room.get('geometry_initialized'),
                      'box_count':room.get('box_count'), 'asset':room_asset},
              'actors':[deepcopy(a) for a in scene['actors'] if a['bound'] or a['room'] or a['costume']
                        or a['sound'] or a['name']['size']],
              'verbs':[deepcopy(v) for v in scene['verbs'] if v['id'] or v['mode']],
              'objects':deepcopy(room.get('live_objects',[])),
              'resources':[deepcopy(r) for r in scene['resources']['entries'] if r['resident']],
              'control':deepcopy(scene['control']),
              'variables':deepcopy(state['vars']),
              'action_bindings':[{'verb_id':v['id'],'slot':v['slot'],'mode':v['mode'],
                                  'key':v['key'],'position':[v['x'],v['y']]}
                                 for v in scene['verbs'] if v['id'] or v['mode']]}
    return {'schema':SCHEMA, 'source':deepcopy(scene['source']), 'checkpoint':deepcopy(checkpoint),
            'observation':deepcopy(obs),
            'assumptions':deepcopy(assumptions), 'variables':deepcopy(state['vars']),
            'actors':deepcopy(scene['actors']), 'verbs':deepcopy(scene['verbs']),
            'control':deepcopy(scene['control']), 'resources':deepcopy(scene['resources']),
            'room':deepcopy(room), 'objects':deepcopy(objects),
            'scaffold':scaffold,
            'actions':{'native_retirements':retirements,'native_scene_changes':changes},
            'evidence':{'scene_sha256':_json_digest(scene),'events_sha256':_json_digest(events),
                        'state_sha256':_json_digest(state),'manifest_sha256':bank['manifest_sha256'],
                        'receipt_sha256':bank['receipt_sha256']},
            'qualification':{'snapshot_scope':'implemented_native_model', 'execution_observed':checkpoint['retired']>0,
                'observation_mask':obs['mask'],'dropped':deepcopy(obs['dropped']),
                'history_complete':False,'rendered':False,'authentic_game_boot':False,
                'actor_visibility':'native_room_snapshot_only' if room.get('actors_initialized') else 'unknown'}}


def capture_observed(vm, bank, *, assumptions):
    """Read a consistent stopped capture; caller owns and serializes the VM."""
    scene1=json.loads(vm.get('scumm-scene-json')); state=vm.state()
    events=json.loads(vm.get('scumm-events-json')); room1=json.loads(vm.get('scumm-room-json'))
    objects=json.loads(vm.get('scumm-object-json'))
    scene2=json.loads(vm.get('scumm-scene-json')); room2=json.loads(vm.get('scumm-room-json'))
    _need(scene1==scene2 and room1==room2, 'stopped capture changed during read')
    return compose_observed(bank=bank,scene=scene1,events=events,state=state,room=room1,
                            objects=objects,assumptions=assumptions)
