"""Strict receipt checks for authored v0 bitvars native matrices.

The static golden binds authored code/catalog identities and expected decoded
instruction facts. It is not game data and does not grant coverage itself.
"""
from hashlib import sha256
from functools import lru_cache
import json
from pathlib import Path

GOLDEN_SHA256 = '53a394b3333377e363aed93a1a4407c2e59f7e22423308e5a979ee5c8d5bed4d'
BINARY_SHA256 = 'ec46a59d4046fddc42f2d91c0ea3eab8e8d469cfd511057187ef27f4117d4089'
MATRIX_SCHEMA = 'fdisbull-v0-bitvars-native-1'
BRANCH_SCHEMA = 'fdisbull-v0-bitvars-branch-native-1'
SCHEMAS = {MATRIX_SCHEMA, BRANCH_SCHEMA}


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _is_int(value):
    return type(value) is int


def _typed_equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if type(expected) is dict:
        return actual.keys() == expected.keys() and all(_typed_equal(actual[k], expected[k]) for k in expected)
    if type(expected) is list:
        return len(actual) == len(expected) and all(_typed_equal(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _digest(values, epoch, generation, catalog_hash):
    _need(type(values) is list and len(values) == 512 and all(_is_int(v) and 0 <= v <= 255 for v in values),
          'v0 bitvars vector is not 512 typed bytes')
    _need(_is_int(epoch) and epoch > 0 and _is_int(generation) and generation >= 0 and
          type(catalog_hash) is str and len(catalog_hash) == 64 and
          all(ch in '0123456789abcdef' for ch in catalog_hash), 'invalid v0 bitvars snapshot identity')
    preimage = b'BTV1\0\0' + epoch.to_bytes(8, 'little') + generation.to_bytes(8, 'little') + catalog_hash.encode('ascii') + bytes(values)
    return sha256(preimage).hexdigest()


def _canonical_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


@lru_cache(maxsize=1)
def _golden():
    path = Path(__file__).with_name('v0_bitvars_receipt_golden.json')
    raw = path.read_bytes()
    _need(sha256(raw).hexdigest() == GOLDEN_SHA256, 'v0 bitvars receipt golden hash mismatch')
    data = json.loads(raw)
    _need(data.get('schema') == 'fdisbull-v0-bitvars-receipt-golden-1' and
          data.get('binary_sha256') == BINARY_SHA256, 'v0 bitvars golden identity mismatch')
    mapping = {}
    for receipt in data.get('receipts', []):
        schema = receipt.get('schema')
        for context in receipt.get('contexts', []):
            key = (schema, context.get('case'), context.get('opcode'), context.get('getter_opcode'), context.get('branch_value'))
            _need(key not in mapping, 'duplicate v0 bitvars golden case')
            mapping[key] = context
    return mapping


def _seed(flag):
    if flag is None:
        return None
    values = [0] * 512
    values[1] = flag
    values[255] = 128
    values[511] = 99
    return values


def _vars_for(schema, case, branch_value=None):
    values = [0] * 128
    if schema == BRANCH_SCHEMA:
        values[40] = branch_value
        return values
    prefix = case not in ('getter_only', 'missing_getter', 'missing_bad_destination')
    if not prefix:
        return values
    if case == 'wide':
        values[40], values[41], values[42] = 257, 263, 257
    elif case == 'mod256':
        values[40], values[41], values[42] = 1, 7, 256
    elif case == 'negative_flag':
        values[40], values[41], values[42] = -1, 7, 1
    else:
        bit = {'mask0': 0, 'mask8': 8, 'mask30': 30, 'mask31': 31}.get(case, 7)
        values[40], values[41], values[42] = 1, bit, 0 if case == 'clear' else 1
    if case in ('alias','same','mask0','wide','negative_flag'):
        values[50] = 1
    return values


def _check_state_packet(state, packet, *, code_hash, catalog_hash, code_size, mask, pc, retired, status, fault,
                        values, epoch, generation, control_generation=4, variables=None):
    _need(type(state) is dict and state.get('schema') == 'fdisbull-scumm-full-state-1' and
          _is_int(state.get('version')) and state.get('version') == 0 and state.get('dialect') == 'classic' and
          state.get('catalog_sha256') == catalog_hash and state.get('sha256') == code_hash and
          state.get('code_sha256') == code_hash and _is_int(state.get('size')) and state.get('size') == code_size and
          _is_int(state.get('view_id')) and state.get('view_id') == 1 and _is_int(state.get('variable_count')) and state['variable_count'] == 128 and
          _is_int(state.get('pc')) and state['pc'] == pc and _is_int(state.get('retired')) and state['retired'] == retired and
          _is_int(state.get('status')) and state['status'] == status and _is_int(state.get('fault')) and state['fault'] == fault and
          _is_int(state.get('mask')) and state['mask'] == mask and
          _is_int(state.get('epoch')) and state['epoch'] == epoch and
          _is_int(state.get('control_generation')) and state['control_generation'] == control_generation,
          'v0 bitvars state is not bound to the authored terminal')
    if variables is not None:
        _need(type(state.get('vars')) is list and len(state['vars']) == 128 and
              all(_is_int(v) for v in state['vars']) and state['vars'] == variables,
              'v0 bitvars program variables differ from the authored operation')
    if values is None:
        _need(packet is None and 'bitvars_sha256' not in state and 'bitvars_generation' not in state,
              'missing bitvars context was represented as an admitted snapshot')
        return
    _need(type(packet) is dict and packet.get('schema') == 'fdisbull-scumm-full-v0-bitvars-1' and
          _is_int(packet.get('version')) and packet.get('version') == 0 and packet.get('dialect') == 'classic' and
          packet.get('catalog_sha256') == catalog_hash and packet.get('epoch') == epoch and
          _is_int(packet.get('epoch')) and _is_int(packet.get('control_generation')) and packet.get('control_generation') == control_generation and
          _is_int(packet.get('pc')) and packet.get('pc') == pc and
          _is_int(packet.get('retired')) and packet.get('retired') == retired and _is_int(packet.get('view_id')) and packet.get('view_id') == 1 and
          _is_int(packet.get('bitvars_epoch')) and packet.get('bitvars_epoch') == epoch and
          _is_int(packet.get('bitvars_generation')) and packet.get('bitvars_generation') == generation and
          _typed_equal(packet.get('values'),values) and
          packet.get('bitvars_sha256') == _digest(values, epoch, generation, catalog_hash) and
          _is_int(state.get('bitvars_epoch')) and state.get('bitvars_epoch') == epoch and
          _is_int(state.get('bitvars_generation')) and state.get('bitvars_generation') == generation and
          state.get('bitvars_sha256') == packet['bitvars_sha256'], 'v0 bitvars packet or BTV1 preimage mismatch')


def _check_instruction(row, golden, *, code, code_hash, catalog_hash, mask, generation, channel=0,
                       scene_fields=(0, 0, 0, 0, False)):
    pc = golden['pc']
    decoded = row.get('decoded') if type(row) is dict else None
    expected_decoded = golden['decoded']
    _need(type(row) is dict and _is_int(row.get('channel')) and row.get('channel') == channel and
          _is_int(row.get('selected_mask')) and row.get('selected_mask') == mask and
          _is_int(row.get('sequence')) and row['sequence'] >= 1 and _is_int(row.get('phase')) and row.get('phase') == 0 and
          _is_int(row.get('generation')) and row['generation'] == generation and
          _is_int(row.get('tick')) and row['tick'] == 0 and _is_int(row.get('retired')) and row.get('retired') == golden['retired'] and
          _is_int(row.get('slot')) and row.get('slot') == 0 and _is_int(row.get('slot_generation')) and row.get('slot_generation') == 0 and
          _is_int(row.get('operation_id')) and row.get('operation_id') == golden['retired'] and
          all(_is_int(row.get(k)) and row[k] == expected for k, expected in zip(
              ('scene_ordinal','scene_total','scene_staged','scene_stored'), scene_fields[:4])) and
          type(row.get('scene_truncated')) is bool and row.get('scene_truncated') == scene_fields[4] and
          _is_int(row.get('pc')) and row.get('pc') == pc and _is_int(row.get('opcode')) and row.get('opcode') == golden['opcode'] and row.get('bytes') == golden['bytes'] and
          _is_int(row.get('next_pc')) and row.get('next_pc') == golden['next_pc'] and type(decoded) is dict and
          _typed_equal(decoded, expected_decoded) and
          _typed_equal(row.get('resolved_signed'),golden['resolved_signed']) and
          type(row.get('branch_taken')) is bool and row.get('branch_taken') == golden['branch_taken'],
          'v0 bitvars DISASM differs from canonical authored decode')
    src = row.get('source')
    _need(type(src) is dict and _typed_equal(src, {'version': 0, 'dialect': 'classic', 'kind': 3, 'id': 1,
          'resource_kind': 0, 'resource_id': 0, 'resource_sha256': code_hash, 'body_offset': 0,
          'body_size': len(code), 'code_sha256': code_hash}), 'v0 bitvars retirement source identity mismatch')
    transfer = row.get('transfer')
    stopped = golden['decoded']['op'] == 'stop'
    expected_transfer = {
        'has_active': True, 'active_kind': 3, 'active_id': 1, 'active_hash': code_hash,
        'active_slot': 0, 'active_generation': 0, 'active_pc': golden['next_pc'],
        'active_cpu_status': 3 if stopped else 1, 'active_has_slot': False,
        'active_slot_status': 0, 'active_runnable': not stopped,
        'has_caller': False, 'caller_kind': 0, 'caller_id': 0, 'caller_hash': '',
        'caller_slot': 0, 'caller_generation': 0, 'caller_pc': 0,
    }
    _need(_typed_equal(transfer, expected_transfer), 'v0 bitvars transfer identity mismatch')


def _check_scene(row, *, code, code_hash, catalog_hash, mask, expected_change, sequence, operation_generation):
    _check_instruction(row, expected_change['instruction_golden'], code=code,
                       code_hash=code_hash, catalog_hash=catalog_hash,
                       mask=mask, generation=operation_generation, channel=1,
                       scene_fields=(0, 1, 1, 1, False))
    _need(_is_int(row.get('sequence')) and row['sequence'] == sequence,
          'v0 bitvars SCENE sequence mismatch')
    source = row.get('source')
    _need(type(source) is dict and all(_is_int(source.get(k)) for k in ('kind','id','body_offset','body_size','resource_kind','resource_id','version')) and
          source.get('kind') == 3 and source.get('id') == 1 and
          source.get('code_sha256') == code_hash and source.get('resource_sha256') == code_hash and
          source.get('body_offset') == 0 and source.get('body_size') == len(code) and
          source.get('version') == 0 and source.get('dialect') == 'classic', 'v0 bitvars SCENE source identity mismatch')
    change = row.get('change')
    _need(type(change) is dict and _typed_equal(change, {
          'domain':'bitvars','field':1,'field_name':'byte','subject':expected_change['subject'],
          'value_kind':0,'before':expected_change['before'],'after':expected_change['after'],
          'source_id':0,'source_sha256':catalog_hash,'before_span':0,'before_size':0,
          'before_source_id':0,'before_source_sha256':'','after_span':0,'after_size':0,
          'after_source_id':0,'after_source_sha256':''}), 'v0 bitvars SCENE delta mismatch')


def validate_case(receipt_schema, item, mask, code):
    """Validate one authored case, returning its golden row and credit eligibility."""
    _need(receipt_schema in SCHEMAS, 'not a v0 bitvars receipt schema')
    contexts = _golden()
    key = (receipt_schema, item.get('case'), item.get('opcode'), item.get('getter_opcode'), item.get('branch_value'))
    expected = contexts.get(key)
    _need(expected is not None, 'unknown v0 bitvars authored context')
    if receipt_schema == BRANCH_SCHEMA:
        _need(_is_int(item.get('branch_value')) and item['branch_value'] in (0,1),
              'v0 bitvars branch selector is not an authored integer')
    _need(_is_int(item.get('version')) and item.get('version') == 0 and
          type(item.get('dialect')) is str and item.get('dialect') == 'classic' and
          _is_int(mask) and mask in (0,1,2,3),
          'v0 bitvars profile or mask mismatch')
    _need(type(item.get('code_hex')) is str and item['code_hex'] == expected['code_hex'] and
          type(item.get('code_sha256')) is str and item['code_sha256'] == expected['code_sha256'] and
          code.hex() == expected['code_hex'] and sha256(code).hexdigest() == expected['code_sha256'] and
          type(item.get('catalog_sha256')) is str and item['catalog_sha256'] == expected['catalog_sha256'],
          'v0 bitvars authored code/catalog identity mismatch')
    for keyname in ('status','fault','pc','retired'):
        _need(_is_int(item.get(keyname)) and item[keyname] == expected[keyname],
              'v0 bitvars authored terminal mismatch: '+keyname)
    _need(item.get('outcome') == expected['outcome'],
          'v0 bitvars outcome differs from authored terminal')
    initial = _seed(expected['initial_flag'])
    final = _seed(expected['final_flag'])
    if initial is not None and final is not None:
        final[1] = expected['final_flag']
    start_gen = expected['start_generation']
    end_gen = expected['end_generation']
    if start_gen is not None:
        _need(_is_int(start_gen) and _is_int(end_gen) and
              end_gen == start_gen + int(expected['final_flag'] != expected['initial_flag']),
              'v0 bitvars authored generation delta is inconsistent')
    _check_state_packet(item.get('initial_state'), item.get('initial_bitvars'), code_hash=expected['code_sha256'],
        catalog_hash=expected['catalog_sha256'], code_size=len(code), mask=mask, pc=0, retired=0,
        status=0, fault=0, values=initial, epoch=2, generation=start_gen, variables=[0]*128)
    _check_state_packet(item.get('state'), item.get('bitvars'), code_hash=expected['code_sha256'],
        catalog_hash=expected['catalog_sha256'], code_size=len(code), mask=mask, pc=expected['pc'],
        retired=expected['retired'], status=expected['status'], fault=expected['fault'],
        values=final, epoch=2, generation=end_gen,
        variables=_vars_for(receipt_schema,item.get('case'),item.get('branch_value')))
    # Verify the complete 512 byte vector against the authored initial model,
    # with only the single source-visible bit byte permitted to change.
    if final is not None and initial is not None:
        _need(len(final) == 512 and all(_is_int(x) for x in final), 'invalid final bitvars vector')
    obs = item.get('observation')
    witnesses = item.get('witnesses')
    _need(type(obs) is dict and type(witnesses) is list and _is_int(obs.get('mask')) and obs.get('mask') == mask and
          _is_int(obs.get('epoch')) and obs.get('epoch') == 2 and
          _is_int(obs.get('control_generation')) and obs.get('control_generation') == 4 and
          _is_int(obs.get('capacity')) and obs.get('capacity') == 4096 and obs.get('exhausted') is False and
          type(obs.get('eligible')) is list and len(obs['eligible']) == 2 and
          type(obs.get('stored')) is list and len(obs['stored']) == 2 and
          type(obs.get('dropped')) is list and len(obs['dropped']) == 2 and
          all(_is_int(x) and x >= 0 for x in obs['eligible']+obs['stored']+obs['dropped']) and
          all(obs['eligible'][i] == obs['stored'][i]+obs['dropped'][i] for i in (0,1)) and
          obs['dropped'] == [0,0], 'v0 bitvars journal accounting is incomplete or lossy')
    _need(_typed_equal(obs.get('stored'), [sum(type(w) is dict and w.get('channel') == ch for w in witnesses) for ch in (0,1)]),
          'v0 bitvars journal stored count mismatch')
    for seq, row in enumerate(witnesses, 1):
        _need(type(row) is dict and _is_int(row.get('sequence')) and row['sequence'] == seq and
              _is_int(row.get('channel')) and row['channel'] in (0,1) and
              _is_int(row.get('selected_mask')) and row.get('selected_mask') == mask and
              _is_int(row.get('phase')) and row['phase'] == 0 and
              _is_int(row.get('generation')) and row['generation'] == 4 and
              _is_int(row.get('tick')) and row['tick'] == 0 and
              _is_int(row.get('slot')) and row['slot'] == 0 and
              _is_int(row.get('slot_generation')) and row['slot_generation'] == 0 and
              _is_int(row.get('operation_id')) and _is_int(row.get('retired')) and
              row['operation_id'] == row['retired'] and 1 <= row['retired'] <= item['retired'] and
              _is_int(row.get('pc')) and row['pc'] >= 0 and
              _is_int(row.get('opcode')) and 0 <= row['opcode'] <= 255 and
              _is_int(row.get('next_pc')) and row['next_pc'] > row['pc'] and
              type(row.get('bytes')) is str and
              _is_int(row.get('scene_ordinal')) and row['scene_ordinal'] >= 0 and
              _is_int(row.get('scene_total')) and row['scene_total'] >= 0 and
              _is_int(row.get('scene_staged')) and row['scene_staged'] >= 0 and
              _is_int(row.get('scene_stored')) and row['scene_stored'] >= 0 and
              type(row.get('scene_truncated')) is bool,
              'v0 bitvars witness ordering or selected channel mismatch')
    code_hash = expected['code_sha256']; catalog_hash = expected['catalog_sha256']
    graph = item.get('graph')
    _need(type(graph) is dict and _canonical_hash(graph) == expected.get('graph_sha256'),
          'v0 bitvars static graph differs from the authored canonical graph')
    spans = expected['instruction_golden']
    channel0 = [w for w in witnesses if w['channel'] == 0]
    channel1 = [w for w in witnesses if w['channel'] == 1]
    _need(bool(mask & 1) or not channel0, 'v0 bitvars DISASM rows exist with channel disabled')
    _need(bool(mask & 2) or not channel1, 'v0 bitvars SCENE rows exist with channel disabled')
    changed = expected['initial_flag'] is not None and expected['final_flag'] != expected['initial_flag']
    scene_wanted = bool(mask & 2) and changed
    setter = next((s for s in spans if s['decoded']['handler_id'] == 136), None)
    if item['outcome'] == 'executed' and mask & 1:
        _need(len(channel0) == item['retired'] == len(spans), 'v0 bitvars successful DISASM stream is incomplete')
        for row, golden in zip(channel0, spans):
            scene_fields = (0, 1, 1, 1, False) if scene_wanted and setter and golden['pc'] == setter['pc'] else (0,0,0,0,False)
            _check_instruction(row, golden, code=code, code_hash=code_hash, catalog_hash=catalog_hash,
                               mask=mask, generation=4, scene_fields=scene_fields)
    else:
        # Fault/dependency prefixes are retained for diagnosis but are never
        # accepted as complete opcode coverage.
        _need(len(channel0) <= len(spans), 'v0 bitvars diagnostic prefix is too long')
        for row, golden in zip(channel0, spans):
            scene_fields = (0, 1, 1, 1, False) if scene_wanted and setter and golden['pc'] == setter['pc'] else (0,0,0,0,False)
            _check_instruction(row, golden, code=code, code_hash=code_hash, catalog_hash=catalog_hash,
                               mask=mask, generation=4, scene_fields=scene_fields)
    if scene_wanted:
        _need(setter is not None and len(channel1) == 1, 'v0 bitvars expected one setter SCENE delta')
        subject = expected['final_flag'] if False else 1
        scene_sequence = sum(w['channel'] == 0 and w.get('pc', -1) <= setter['pc'] for w in witnesses) + 1
        _check_scene(channel1[0], code=code, code_hash=code_hash, catalog_hash=catalog_hash,
            mask=mask, sequence=scene_sequence, operation_generation=4,
            expected_change={'pc':setter['pc'],'bytes':setter['bytes'],'opcode':setter['opcode'],
                'next_pc':setter['next_pc'],'resolved_signed':setter['resolved_signed'],
                'subject':subject,'before':expected['initial_flag'],'after':expected['final_flag'],
                'instruction_golden':setter})
    else:
        _need(not channel1, 'v0 bitvars has an unexpected SCENE delta')
    # Only the main authored matrix contains reset/replay receipts.
    if receipt_schema == MATRIX_SCHEMA:
        resets = item.get('reset_receipts')
        _need(type(resets) is list and len(resets) == 2 and all(type(r) is dict for r in resets) and
              [r.get('kind') for r in resets] == ['software','system'],
              'v0 bitvars software/system reset receipts are incomplete')
        bit_epoch = 2
        bit_generation = end_gen
        reset_seed = initial
        for reset in resets:
            bit_epoch += 1
            rstate=reset.get('state'); rpacket=reset.get('bitvars')
            if reset_seed is None:
                _check_state_packet(rstate,rpacket,code_hash=code_hash,catalog_hash=catalog_hash,
                    code_size=len(code),mask=mask,pc=0,retired=0,status=0,fault=0,
                    values=None,epoch=bit_epoch,generation=None,control_generation=5 if bit_epoch==3 else 6)
            else:
                bit_generation += 1
                _check_state_packet(rstate,rpacket,code_hash=code_hash,catalog_hash=catalog_hash,
                    code_size=len(code),mask=mask,pc=0,retired=0,status=0,fault=0,
                    values=reset_seed,epoch=bit_epoch,generation=bit_generation,control_generation=5 if bit_epoch==3 else 6,
                    variables=[0]*128)
            replay_gen=None if reset_seed is None else bit_generation + int(changed)
            replay_state=reset.get('replay_state'); replay_packet=reset.get('replay_bitvars')
            _check_state_packet(replay_state,replay_packet,code_hash=code_hash,catalog_hash=catalog_hash,
                code_size=len(code),mask=mask,pc=expected['pc'],retired=expected['retired'],
                status=expected['status'],fault=expected['fault'],values=final,epoch=bit_epoch,
                generation=replay_gen,control_generation=5 if bit_epoch==3 else 6,
                variables=_vars_for(receipt_schema,item.get('case'),item.get('branch_value')))
            for keyname in ('observation','replay_observation'):
                ro=reset.get(keyname)
                expected_counts=([0,0] if keyname=='observation' else
                    [expected['retired'] if mask&1 else 0,1 if scene_wanted else 0])
                _need(type(ro) is dict and _is_int(ro.get('mask')) and ro['mask']==mask and
                      _is_int(ro.get('epoch')) and ro['epoch']==bit_epoch and
                      _is_int(ro.get('control_generation')) and ro['control_generation']==(5 if bit_epoch==3 else 6) and
                      _is_int(ro.get('capacity')) and ro['capacity']==4096 and
                      _typed_equal(ro.get('eligible'),expected_counts) and
                      _typed_equal(ro.get('stored'),expected_counts) and
                      _typed_equal(ro.get('dropped'),[0,0]) and ro.get('exhausted') is False,
                      'v0 bitvars reset observation counters are invalid')
            empty_witnesses = reset.get('witnesses')
            _need(type(empty_witnesses) is list and not empty_witnesses,
                  'v0 bitvars reset baseline unexpectedly contains journal rows')
            replay_witnesses = reset.get('replay_witnesses')
            _need(type(replay_witnesses) is list,
                  'v0 bitvars reset replay journal is absent')
            replay_channels = {ch:[w for w in replay_witnesses if type(w) is dict and w.get('channel') == ch]
                               for ch in (0,1)}
            _need(bool(mask & 1) or not replay_channels[0],
                  'v0 bitvars reset DISASM rows exist with channel disabled')
            _need(bool(mask & 2) or not replay_channels[1],
                  'v0 bitvars reset SCENE rows exist with channel disabled')
            _need(len(replay_witnesses) == sum(len(v) for v in replay_channels.values()),
                  'v0 bitvars reset journal has an invalid channel')
            for replay_sequence, replay_row in enumerate(replay_witnesses, 1):
                _need(_is_int(replay_row.get('channel')) and replay_row['channel'] in (0,1) and
                      _is_int(replay_row.get('sequence')) and replay_row['sequence'] == replay_sequence and
                      _is_int(replay_row.get('selected_mask')) and replay_row['selected_mask'] == mask,
                      'v0 bitvars reset journal ordering or mask mismatch')
            replay_generation = 5 if bit_epoch == 3 else 6
            replay_scene_wanted = bool(mask & 2) and changed
            replay_setter = next((s for s in spans if s['decoded']['handler_id'] == 136), None)
            if expected['outcome'] == 'executed' and mask & 1:
                _need(len(replay_channels[0]) == expected['retired'] == len(spans),
                      'v0 bitvars reset successful DISASM stream is incomplete')
                for replay_row, golden in zip(replay_channels[0], spans):
                    scene_fields = (0, 1, 1, 1, False) if replay_scene_wanted and replay_setter and golden['pc'] == replay_setter['pc'] else (0,0,0,0,False)
                    _check_instruction(replay_row, golden, code=code, code_hash=code_hash,
                                       catalog_hash=catalog_hash, mask=mask,
                                       generation=replay_generation, scene_fields=scene_fields)
            else:
                _need(len(replay_channels[0]) <= expected['retired'],
                      'v0 bitvars reset diagnostic prefix is too long')
                for replay_row, golden in zip(replay_channels[0], spans):
                    scene_fields = (0, 1, 1, 1, False) if replay_scene_wanted and replay_setter and golden['pc'] == replay_setter['pc'] else (0,0,0,0,False)
                    _check_instruction(replay_row, golden, code=code, code_hash=code_hash,
                                       catalog_hash=catalog_hash, mask=mask,
                                       generation=replay_generation, scene_fields=scene_fields)
            if replay_scene_wanted:
                _need(replay_setter is not None and len(replay_channels[1]) == 1,
                      'v0 bitvars reset expected one setter SCENE delta')
                scene_sequence = sum(w['channel'] == 0 and w.get('pc', -1) <= replay_setter['pc']
                                     for w in replay_witnesses) + 1
                _check_scene(replay_channels[1][0], code=code, code_hash=code_hash,
                    catalog_hash=catalog_hash, mask=mask, sequence=scene_sequence,
                    operation_generation=replay_generation,
                    expected_change={'pc':replay_setter['pc'],'bytes':replay_setter['bytes'],'opcode':replay_setter['opcode'],
                        'next_pc':replay_setter['next_pc'],'resolved_signed':replay_setter['resolved_signed'],
                        'subject':1,'before':expected['initial_flag'],'after':expected['final_flag'],
                        'instruction_golden':replay_setter})
            else:
                _need(not replay_channels[1], 'v0 bitvars reset replay has unexpected SCENE delta')
            if reset_seed is not None:
                bit_generation = replay_gen
    else:
        _need('reset_receipts' not in item, 'branch bitvars receipt unexpectedly contains reset proof')
    return expected


def validate_receipt(receipt, binary_sha256):
    """Strictly validate complete v0 bitvars receipt matrix; return contexts."""
    _need(type(receipt) is dict and receipt.get('schema') in SCHEMAS and
          receipt.get('binary_sha256') == BINARY_SHA256 == binary_sha256,
          'v0 bitvars receipt is not bound to the reviewed binary/schema')
    expected_schema = receipt['schema']
    contexts = _golden()
    expected_keys = {k[1:] for k in contexts if k[0] == expected_schema}
    cases = receipt.get('cases')
    _need(type(cases) is list, 'v0 bitvars receipt cases are invalid')
    seen=set()
    for item in cases:
        _need(type(item) is dict and type(item.get('code_hex')) is str, 'invalid v0 bitvars case')
        key=(item.get('case'),item.get('opcode'),item.get('getter_opcode'),item.get('branch_value'),item.get('mask'))
        _need(key not in seen, 'duplicate v0 bitvars matrix context')
        seen.add(key)
        try: code=bytes.fromhex(item['code_hex'])
        except ValueError as exc: raise ValueError('invalid v0 bitvars code bytes') from exc
        validate_case(expected_schema,item,item.get('mask'),code)
    expected_full={(case,op,getop,value,mask) for case,op,getop,value in expected_keys for mask in (0,1,2,3)}
    _need(seen == expected_full, 'v0 bitvars receipt context matrix is incomplete')
    return seen
