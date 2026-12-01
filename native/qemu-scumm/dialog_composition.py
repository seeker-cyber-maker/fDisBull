"""Strict logical dialog snapshot; digests bind bytes, not historical authenticity."""
from hashlib import sha256
import json

def _int(v,lo,hi):
    if type(v) is not int or not lo<=v<=hi: raise ValueError('invalid dialog integer')
    return v

def _bool(v):
    if type(v) is not bool: raise ValueError('invalid dialog boolean')
    return int(v)

def _hash(v):
    if type(v) is not str or len(v)!=64 or any(c not in '0123456789abcdef' for c in v): raise ValueError('invalid digest')
    return v

def dialog_snapshot_bytes(d):
    p=d['profile'];m=d['message'];u=d['ui'];out=bytearray()
    if set(p)!={'version','dialect','maniac','demo','old256','color16','platform_profile','plain_ltr','plain_conversion','enhancements_disabled','translation_disabled','screen_width','screen_top','screen_id','strip_count','screen_topline','screen_height','catalog_sha256'}:raise ValueError('invalid profile fields')
    if set(m)!={'generation','have_msg','talk_delay','msg_count','buffer_pos','v1_talking_actor','renderer_start_left','renderer_charset_id','keep_text','have_actor_speech_msg','charset_color','renderer_color','string_slot_color','default_text_speed','charset_disable_offsets_x','renderer_center','force_2byte_height'}:raise ValueError('invalid message fields')
    if set(u)!={'generation','has_mask','post_gui_mask','first_char','focus_active','text_screen','left','top','right','next_left','next_top','text_rect','focus'}:raise ValueError('invalid ui fields')
    def put(v,n,signed=False):out.extend(_int(v,-(1<<(8*n-1)) if signed else 0,(1<<(8*n-1))-1 if signed else (1<<(8*n))-1).to_bytes(n,'little',signed=signed))
    put(1,1)
    for k in ('version','dialect','maniac','demo','old256','color16','platform_profile','plain_ltr','plain_conversion','enhancements_disabled','translation_disabled'):put(p[k],1)
    put(p['screen_width'],2);put(p['screen_top'],4,True);put(p['screen_id'],2);put(p['strip_count'],2);put(p['screen_topline'],4,True);put(p['screen_height'],4,True);out.extend(_hash(p['catalog_sha256']).encode());put(d['dialog_epoch'],8)
    put(m['generation'],8)
    for k in ('have_msg','talk_delay','msg_count','buffer_pos','v1_talking_actor','renderer_start_left','renderer_charset_id'):put(m[k],4,True)
    for k in ('keep_text','have_actor_speech_msg'):put(_bool(m[k]),1)
    for k in ('charset_color','renderer_color','string_slot_color'):put(m[k],1)
    put(m['default_text_speed'],2)
    for k in ('charset_disable_offsets_x','renderer_center','force_2byte_height'):put(_bool(m[k]),1)
    put(u['generation'],8)
    for k in ('has_mask','post_gui_mask','first_char','focus_active'):put(_bool(u[k]),1)
    put(u['text_screen'],2)
    for k in ('left','top','right','next_left','next_top'):put(u[k],4,True)
    for k in ('text_rect','focus'):
        if type(u[k]) is not list or len(u[k])!=4:raise ValueError('invalid rectangle')
        for x in u[k]:put(_int(x,-32768,32767),4,True)
    if len(d['top'])!=p['strip_count'] or len(d['bottom'])!=p['strip_count']:raise ValueError('strip count mismatch')
    for top,bottom in zip(d['top'],d['bottom']):put(_int(top,0,p['screen_height']),4,True);put(_int(bottom,0,p['screen_height']),4,True)
    return bytes(out)

def compose_dialog(*,catalog_bytes,state,dialog):
    catalog=json.loads(catalog_bytes);profile=dialog['profile'];initial=catalog['dialog_context'];h=sha256(catalog_bytes).hexdigest()
    if catalog.get('version') not in (0,1,2) or type(catalog.get('version')) is not int or catalog.get('dialect')!='classic':raise ValueError('unsupported profile')
    if profile['version']!=catalog['version'] or type(profile['version']) is not int or profile['dialect']!=0 or type(profile['dialect']) is not int or profile['catalog_sha256']!=h:raise ValueError('profile binding mismatch')
    if set(initial)!={'schema_version','maniac','demo','old256','color16','platform_profile','plain_ltr','plain_conversion','enhancements_disabled','translation_disabled','screen_width','screen_top','screen_id','strip_count','screen_topline','screen_height','initial_message','initial_ui','initial_top','initial_bottom'}:raise ValueError('invalid catalog fields')
    if type(initial['schema_version']) is not int or initial['schema_version']!=1:raise ValueError('invalid schema version')
    for key in ('maniac','demo','old256','color16','platform_profile','plain_ltr','plain_conversion','enhancements_disabled','translation_disabled','screen_width','screen_top','screen_id','strip_count','screen_topline','screen_height'):
        if type(initial[key]) is not int or type(profile[key]) is not int or initial[key]!=profile[key]:raise ValueError('catalog profile mismatch')
    resource=catalog.get('resource_context');actor=catalog.get('actor_context')
    if type(resource) is not dict or resource.get('game')!=('maniac' if profile['maniac'] else 'other') or (actor is not None and (type(actor) is not dict or actor.get('game') not in ('maniac','zak','other') or (actor.get('game')=='maniac')!=bool(profile['maniac']))):raise ValueError('game profile mismatch')
    room=catalog.get('room_context')
    if room is not None and (type(room) is not dict or room.get('profile') not in ('classic_dos_small_header_non_he_maniac_zak','classic_amiga_v2_small_header_non_he_maniac') or (room['profile'] == 'classic_amiga_v2_small_header_non_he_maniac') != (profile['platform_profile'] == 2)):raise ValueError('room and dialog platform profiles conflict')
    if actor is not None and profile['version']==2 and (type(actor.get('maniac_v2_demo')) is not bool or actor['maniac_v2_demo']!=bool(profile['maniac'] and profile['demo'])):raise ValueError('actor demo mismatch')
    if (profile['platform_profile'] not in (1,2) or (profile['platform_profile']==2 and (profile['version']!=2 or profile['maniac']!=1))) or any(profile[k]!=1 for k in ('plain_ltr','plain_conversion','enhancements_disabled','translation_disabled')) or any(profile[k] not in (0,1) for k in ('maniac','demo','old256','color16')) or (profile['version']==0 and profile['maniac']!=1):raise ValueError('unsupported dialog profile')
    _int(profile['strip_count'],1,256);_int(profile['screen_width'],1,32768);_int(profile['screen_id'],0,3);_int(profile['screen_height'],1,2147483647)
    if profile['screen_width']%8 or profile['strip_count']!=profile['screen_width']//8:raise ValueError('screen strip mismatch')
    initial_message=initial['initial_message'];initial_ui=initial['initial_ui']
    if initial_message['generation']!=0 or type(initial_message['generation']) is not int or initial_ui['generation']!=0 or type(initial_ui['generation']) is not int or initial_message['renderer_charset_id']!=0 or initial_message['keep_text'] is not False or initial_message['have_actor_speech_msg'] is not False or initial_ui['has_mask'] is not False or initial_ui['post_gui_mask'] is not False:raise ValueError('invalid initial model')
    initial_packet={'profile':profile,'message':initial_message,'ui':initial_ui,'dialog_epoch':0,'top':initial['initial_top'],'bottom':initial['initial_bottom']}
    dialog_snapshot_bytes(initial_packet)
    for obj in (initial_message,dialog['message']):
        _int(obj['have_msg'],0,255);_int(obj['talk_delay'],-32768,32767);_int(obj['msg_count'],0,255);_int(obj['buffer_pos'],0,512);_int(obj['v1_talking_actor'],0,255)
    if dialog['message']['renderer_charset_id']!=0 or type(dialog['message']['renderer_charset_id']) is not int:raise ValueError('invalid renderer identity')
    for k in ('catalog_sha256','epoch','control_generation','retired','pc','view_id'):
        if dialog[k]!=state[k] or (k!='catalog_sha256' and type(dialog[k]) is not int):raise ValueError('checkpoint mismatch')
    if state['catalog_sha256']!=h or type(state['version']) is not int or state['version']!=catalog['version'] or state['dialect']!='classic':raise ValueError('state profile mismatch')
    if dialog['schema']!='fdisbull-scumm-full-dialog-1' or type(dialog['dialog_epoch']) is not int or dialog['dialog_epoch']!=state['dialog_epoch'] or type(state['dialog_epoch']) is not int:raise ValueError('dialog epoch mismatch')
    if state['dialog_message_generation']!=dialog['message']['generation'] or state['dialog_ui_generation']!=dialog['ui']['generation'] or type(state['dialog_message_generation']) is not int or type(state['dialog_ui_generation']) is not int:raise ValueError('dialog generation mismatch')
    data=dialog_snapshot_bytes(dialog)
    if len(data)!=214+8*profile['strip_count'] or _hash(dialog['dialog_sha256'])!=sha256(data).hexdigest() or state['dialog_sha256']!=dialog['dialog_sha256']:raise ValueError('dialog digest mismatch')
    return {'dialog':dialog,'qualification':'logical authored initial model; no pixel, speech or historical provenance claim'}
