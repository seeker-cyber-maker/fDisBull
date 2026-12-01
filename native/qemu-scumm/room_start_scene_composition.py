"""Bind an authored LOADROOM START stop to its owners and typed event journal.

This qualifies the START slice only. A blocked parent is still awaiting EXIT and
the remaining room transition phases; no display or guest child is implied.
"""
from hashlib import sha256

from events3_composition import SceneInputError, compose_events3, load_full_scheduler_views
from start_scene_changes import ORDER, validate_start_changes


def need(condition, message):
    if not condition:
        raise SceneInputError(message)


def field_values(packet):
    message = packet['dialog']['message']
    ui = packet['dialog']['ui']
    room = packet['room']['state']
    return {('dialog', 1): message['have_msg'],
            ('dialog', 2): message['talk_delay'],
            ('dialog', 5): message['keep_text'],
            ('text_ui', 1): ui['next_left'],
            ('text_ui', 2): ui['next_top'],
            ('room', 6): room['do_effect'],
            ('room', 7): room['screen_effect_flag'],
            ('room', 8): room['new_effect']}


def compose_start(*, before, after, continuation, journal, code, catalog_bytes):
    """Validate one stopped, source-bound START transition and observation loss."""
    need(type(code) is bytes and type(catalog_bytes) is bytes and
         type(before) is dict and type(after) is dict and type(continuation) is dict and
         type(journal) is dict, 'invalid START inputs')
    initial, final = before['state'], after['state']
    need(initial['status'] == 0 and initial['retired'] == 0 and
         final['status'] == 6 and final.get('blocked_reason') == 'room_transition_required' and
         final.get('room_load_target_known') is True and final.get('room_load_target') == 2,
         'START terminal mismatch')
    need(continuation.get('schema') == 'fdisbull-scumm-full-room-continuation-1' and
         continuation.get('active') is True and continuation.get('phase') == 'after_start',
         'START continuation missing')
    operation = continuation.get('operation')
    checkpoint = continuation.get('checkpoint')
    need(type(operation) is dict and type(checkpoint) is dict,
         'START continuation malformed')
    pc = 0 if code == bytes.fromhex('720200') else 4 if code == bytes.fromhex('1a280200f22800') else None
    need(pc is not None and final['pc'] == pc and final['retired'] == pc // 4 and
         all(checkpoint.get(k) == final.get(v) for k, v in
             (('epoch', 'epoch'), ('control_generation', 'control_generation'),
              ('retired', 'retired'), ('pc', 'pc'), ('view_id', 'view_id'),
              ('status', 'status'))) and checkpoint.get('slot') == 1,
         'START checkpoint mismatch')
    catalog_hash = sha256(catalog_bytes).hexdigest()
    code_hash = sha256(code).hexdigest()
    need(continuation.get('epoch') == operation.get('epoch') and
         continuation.get('next_id') == operation.get('id') and
         type(operation.get('epoch')) is int and operation['epoch'] >= 1 and
         type(operation.get('id')) is int and operation['id'] >= 1 and
         operation.get('source_view_id') == final['view_id'] == 1 and
         operation.get('source_kind') == 0 and operation.get('slot') == 1 and
         operation.get('slot_generation') == 1 and operation.get('script_id') == 1 and
         operation.get('pc') == pc and operation.get('next_pc') == pc + 2 and
         operation.get('opcode') == code[pc] and
         operation.get('code_sha256') == operation.get('resource_sha256') == code_hash and
         operation.get('catalog_sha256') == catalog_hash and
         operation.get('resource_kind') == 0 and operation.get('resource_id') == 1 and
         operation.get('target') == 2 and operation.get('parent_retired') == pc // 4,
         'START source or operation mismatch')
    old, new = field_values(before), field_values(after)
    expected = {('dialog', 1): 0, ('dialog', 2): 0, ('dialog', 5): False,
                ('text_ui', 1): before['text']['xpos'],
                ('text_ui', 2): before['text']['ypos'] + before['dialog']['profile']['screen_top'],
                ('room', 6): 0, ('room', 7): 0,
                ('room', 8): before['room']['state']['switch_effect']}
    need(new == expected, 'START owner result mismatch')
    need(before['speech']['digi_mode'] == after['speech']['digi_mode'] and
         before['speech']['handle_state'] == after['speech']['handle_state'] and
         before['actors']['actors'] == after['actors']['actors'] and
         before['resources']['resources'] == after['resources']['resources'] and
         all(before['text'][key] == after['text'][key] for key in
             ('actor_to_print', 'xpos', 'ypos', 'right', 'center', 'overhead',
              'has_source', 'charset_sha256', 'source')),
         'START changed an unrelated owner')
    bank = load_full_scheduler_views(root_code=code, catalog_bytes=catalog_bytes,
                                     state=final, resources=after['resources'],
                                     root_view_id=1, script_bytes={})
    composed = compose_events3(bank=bank, journal=journal, scene=final,
                               catalog_bytes=catalog_bytes, dialog=after['dialog'],
                               speech=after['speech'], actors=after['actors'], room=after['room'])
    witnesses = composed['witnesses']
    start_rows = [w for w in witnesses if w['phase'] == 3]
    changes = [w['change'] for w in start_rows]
    validate_start_changes(changes, catalog_hash)
    expected_changes = [(key, old[key], new[key]) for key in ORDER if old[key] != new[key]]
    need(journal['eligible'][1] ==
         (len(expected_changes) if journal['mask'] & 2 else 0),
         'START eligibility mismatch')
    need(journal['eligible'][0] == (pc // 4 if journal['mask'] & 1 else 0),
         'START retirement eligibility mismatch')
    for row in start_rows:
        src = row['source']
        need(row['channel'] == 1 and row['operation_id'] == operation['id'] and
             row.get('transition') == {'epoch': operation['epoch'],
                                       'id': operation['id'], 'phase': 'start'},
             'START witness transition mismatch')
        need(row['retired'] == operation['parent_retired'] and row['pc'] == pc and
             row['next_pc'] == pc and row['bytes'] == code[pc:pc+2].hex(),
             'START witness position mismatch')
        need(row['slot'] == operation['slot'] and
             row['slot_generation'] == operation['slot_generation'] and
             src['id'] == operation['source_view_id'] and
             src['code_sha256'] == operation['code_sha256'] and
             row['change']['source_sha256'] == catalog_hash,
             'START witness source mismatch')
    if journal['mask'] & 2 and journal['dropped'][1] == 0:
        need([(c['domain'], c['field'], c['before'], c['after']) for c in changes] ==
             [(key[0], key[1], int(old_value), int(new_value))
              for key, old_value, new_value in expected_changes],
             'START changed-only history mismatch')
    return {'schema': 'fdisbull-scumm-room-start-scene-1',
            'operation': {'epoch': operation['epoch'], 'id': operation['id'],
                          'source_sha256': code_hash, 'catalog_sha256': catalog_hash,
                          'pc': pc, 'target': 2},
            'changed_fields': [(key[0], key[1]) for key, _, _ in expected_changes],
            'visible_start_changes': len(changes),
            'history_complete': bool(journal['mask'] & 2 and journal['dropped'][1] == 0),
            'state': 'blocked_after_start'}
