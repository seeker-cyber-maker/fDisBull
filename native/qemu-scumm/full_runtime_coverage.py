#!/usr/bin/env python3
"""Build a receipt-qualified coverage ledger from the pinned 768-row audit.

Decoding or an entry in CASES is not a passed semantic test. Only an explicit
successful case receipt for the same version, dialect and mask changes a row's
coverage from pending to observed for that bounded case.
"""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import struct
import json
from pathlib import Path
from functools import lru_cache
from full_runtime_fixtures import CASES
from full_alias_fixtures import STOP,DUMMY,CLASSIC_SWITCH
from full_service_fixtures import RANDOM_CASES
from full_range_fixtures import RANGE_CASES
from v0_bitvars_coverage import SCHEMAS as V0_BITVARS_SCHEMAS, validate_receipt as validate_v0_bitvars_receipt

MASKS=(0,1,2,3)
DIALECTS=('classic','nes','c64')
REFERENCE='38af1883a2eb7a622c31bfc3708888bbcc47db48'
TEXT_PRINT_CASES={
    0:{'direct':'executed','direct_2e':'executed','direct_ae':'executed','variable':'executed',
       'ego':'executed','ego_75':'executed','ego_wide':'executed','in_room':'dependency',
       'room_unknown':'dependency','control':'executed','narrator':'dependency',
       'bad_actor':'fault','missing':'dependency','truncated':'fault'},
    1:{'direct':'executed','variable':'executed','ego':'executed','in_room':'dependency',
       'room_unknown':'dependency','control':'dependency','narrator':'dependency',
       'bad_actor':'fault','missing':'dependency','truncated':'fault'},
    2:{'direct':'executed','variable':'executed','ego':'executed','in_room':'dependency',
       'room_unknown':'dependency','control':'dependency','narrator':'dependency',
       'bad_actor':'fault','missing':'dependency','truncated':'fault'}}
TEXT_PRINT_CASES_2={v:{name:('executed' if name=='control' else outcome)
    for name,outcome in cases.items()} for v,cases in TEXT_PRINT_CASES.items()}
TEXT_PRINT_CASES_BY_SCHEMA={'fdisbull-text-print-native-1':TEXT_PRINT_CASES,
                            'fdisbull-text-print-native-2':TEXT_PRINT_CASES_2}
TEXT_PRINT_SCHEMAS=set(TEXT_PRINT_CASES_BY_SCHEMA)
TEXT_PRINT_CONTROL_CODE=bytes.fromhex('14014104070000')
TEXT_PRINT_ALIAS_CASES={(0,'direct',0x14),(0,'direct_2e',0x2e),(0,'direct_ae',0xae),
    (0,'variable',0x94),(0,'ego',0x0d),(0,'ego_75',0x75),
    (1,'direct',0x14),(1,'variable',0x94),(1,'ego',0xd8),
    (2,'direct',0x14),(2,'variable',0x94),(2,'ego',0xd8)}
POSITION_CASES={
    0:{'v0_actor0':(0,1),'actor':(0,1),'negative_no_actor':(1,),
       'v0_wide_no_actor':(1,),'bad_destination':(0,)},
    1:{'local':(0,1),'actor':(0,1),'zero_no_actor':(0,1),'inventory':(0,),
       'inventory_offroom':(0,),'inventory_unknown_room':(0,),
       'inventory_incomplete':(0,),'local_incomplete':(0,),'notfound':(0,),
       'no_object':(0,),'no_actor':(0,),'negative_no_actor':(1,),
       'wide_positive':(1,),'bad_destination':(0,)},
    2:{'local':(0,1),'actor':(0,1),'zero_no_actor':(0,1),'inventory':(0,),
       'inventory_offroom':(0,),'inventory_unknown_room':(0,),
       'inventory_incomplete':(0,),'local_incomplete':(0,),'notfound':(0,),
       'no_object':(0,),'no_actor':(0,),'negative_no_actor':(1,),
       'wide_positive':(1,),'bad_destination':(0,)}}
POSITION_FAILURES={'inventory_unknown_room':'dependency','inventory_incomplete':'dependency',
    'local_incomplete':'dependency','no_object':'dependency','no_actor':'dependency',
    'bad_destination':'fault','v0_wide_no_actor':'fault'}
POSITION_OPCODE_HANDLER={
    (0,'x'):(0x47,20,'o2_getActorX'),(0,'y'):(0x27,21,'o2_getActorY'),
    (1,'x'):(0x43,20,'o2_getActorX'),(1,'y'):(0x23,21,'o2_getActorY'),
    (2,'x'):(0x43,20,'o2_getActorX'),(2,'y'):(0x23,21,'o2_getActorY')}
NARRATOR_STANDARD=bytes.fromhex('1a0309001a07080014ff48690000')
NARRATOR_CODES={
    (0,'plain'):bytes.fromhex('1a03091a0a0814ff48690000'),
    (1,'plain'):NARRATOR_STANDARD,(2,'plain'):NARRATOR_STANDARD,
    (1,'demo'):NARRATOR_STANDARD,(2,'demo'):NARRATOR_STANDARD,
    (2,'empty'):bytes.fromhex('1a0309001a07080014ff0000'),
    (2,'long'):bytes.fromhex('1a0309001a07080014ff')+b'Q'*48+b'\0\0',
    (2,'long_loss'):bytes.fromhex('1a0309001a07080014ff')+b'Q'*48+b'\0\0',
    (2,'main_screen'):NARRATOR_STANDARD,
}
NARRATOR_CONTEXTS={(v,name,mask) for (v,name) in NARRATOR_CODES
    for mask in ((3,) if name=='long_loss' else MASKS)}
NARRATOR_ADMISSIONS={
    'prior_mask':'SCUMM_FULL: invalid dialog initial model',
    'invalid_profile':'SCUMM_FULL: invalid dialog plain_ltr',
    'strip_count':'SCUMM_FULL: dialog strip count conflicts with screen width',
    'odd_width':'SCUMM_FULL: dialog strip count conflicts with screen width',
    'text_dialog_width':'SCUMM_FULL: text and dialog screen widths conflict',
    'text_camera_width':'SCUMM_FULL: text and camera screen widths conflict',
}
LEGACY_SCHEMAS={'fdisbull-scumm-full-runtime-test-receipt-1','fdisbull-scumm-full-alias-receipt-1',
                'fdisbull-scumm-full-service-test-receipt-1','fdisbull-scumm-full-range-test-receipt-1'}

WITNESS_SCHEMAS={'fdisbull-object-preposition-native-1','fdisbull-object-query-native-1',
                 'fdisbull-v0-actor-native-1','fdisbull-scumm-moving-native-1',
                 'fdisbull-audio-native-1','fdisbull-camera-native-1','fdisbull-ui-follow-native-1',
                 'fdisbull-object-v1-native-1','fdisbull-ui-follow-v0-native-1',
                 'fdisbull-object-inventory-native-1','fdisbull-text-print-native-1',
                 'fdisbull-dialog-narrator-native-1','fdisbull-object-position-native-1',
                 'fdisbull-text-print-native-2','fdisbull-actor-elevation-native-1',
                 'fdisbull-elevation-branch-scene-native-1','fdisbull-room-color-native-1',
                 'fdisbull-room-load-same-native-1','fdisbull-room-load-branch-scene-native-1',
                 'fdisbull-v0-bitvars-native-1','fdisbull-v0-bitvars-branch-native-1'}

ELEVATION_NATIVE_SCHEMA='fdisbull-actor-elevation-native-1'
ELEVATION_BRANCH_SCHEMA='fdisbull-elevation-branch-scene-native-1'
ELEVATION_SCHEMAS={ELEVATION_NATIVE_SCHEMA,ELEVATION_BRANCH_SCHEMA}
ROOM_COLOR_SCHEMA='fdisbull-room-color-native-1'
ROOM_LOAD_SAME_SCHEMA='fdisbull-room-load-same-native-1'
ROOM_LOAD_BRANCH_SCHEMA='fdisbull-room-load-branch-scene-native-1'
ROOM_LOAD_SCHEMAS={ROOM_LOAD_SAME_SCHEMA,ROOM_LOAD_BRANCH_SCHEMA}
ROOM_LOAD_SAME_CASES=('same0_direct','same2_direct','same0_var','same2_var',
    'same2_var_zak','same255_direct','same255_var','already_redraw','different',
    'different0','to_zero','different_missing_room','wide0','wide2','negative',
    'missing_actor','unknown_room','missing_room','badvar')
ROOM_LOAD_BRANCH_CODE=bytes.fromhex('1a2801004828010005007202180200720300')

# Receipt-pinned input catalog digests from the frozen private authored writers.

# Hashes only; private catalogs and target bytes remain outside the repository.

ROOM_COLOR_CATALOG_SHA256={
    (1, 'alias', 51):'4472f01c4d86393b7631b2bdf5239f19425d17477a7f8f5c00e10d13ff2d625d',
    (1, 'alias', 115):'645f30c9e52afea3ae77cde59e398ee012b6912670068711ba16843264fef169',
    (1, 'alias', 179):'8406eaaaa1a10e91c3da5203ecf363627de863dde8bd8d9ef5e52988264fe869',
    (1, 'alias', 243):'e6b2c90c5f4f77dcc26f88bed2ab7467d9e8c5bcb30f9a50eacbb82634933d1b',
    (1, 'wide', 243):'82ed56bdabd153df90e16b59b5fb89147bfd9c22dc0a6187c768ca92c001b069',
    (1, 'negative', 243):'40a5d625c952cab892862ac18ddaa9ba2eb4e4db298e5c736ee6d55a0bdc2442',
    (1, 'unchanged', 51):'2c1920f4e3580255bbe9aa9b04431c1d723b2309ef00f4d8b8a547695ad17229',
    (1, 'default_badvar', 179):'e85faca62371c85674373ed3997629538df31e6271ab23a8d26548b0a8d07945',
    (1, 'missing_room', 51):'81d60c19d454ff808dcb1032410377d26b003ce0aca4d4f3dfbd1731ee06d299',
    (1, 'missing_actor', 51):'cd35786b4e41edc45ceb13e434528cc65428448f7f81beea8688f6d72ee124c5',
    (1, 'default', 51):'95bb7a5d37b3d528d5b566ed1850098e5f70c09246705c5023c5ec2f1223eb22',
    (1, 'default', 115):'5bf5be4318f92f802525f2ea95a3fba4da8e081693e6fc5bde79b84ac4e1ff37',
    (1, 'default', 179):'1ed4bf6b15051dd312465f34cf75e4dcafe340d168c73d7949eb73ce049f1ca6',
    (1, 'default', 243):'32b9b9eb6547cceb14c25d791dac48bd3aaf9a6cb397dc270baddbd32620cad1',
    (1, 'default_zero', 243):'f6a909e6b4c9472bd251a1e035d18b2bc1b3454e4254634085797eb1c99161db',
    (1, 'default_high', 243):'0cfd59202acbc7654b0d5e29a48c1345085a0fadc902e9433d2261abb58b4290',
    (1, 'wide_b', 243):'3f229fa7ea8edfc622bc2ff44683fe4753c28e8bde1da6aa39710cf67364831d',
    (2, 'alias', 51):'754dd8aae904bc2e3136ab3b6fab7f47999088d590edb3d915a5460ef3d630a1',
    (2, 'alias', 115):'1b958777564c90ad8dc55eacbbf1e7011c9b051a1fd12d38aecf7e3b363c58d3',
    (2, 'alias', 179):'77b52037dc6f007f4a87ba4f2f33cdaae0cca3ca625dd9affb32155b1d792f96',
    (2, 'alias', 243):'48d56560b260647488b8f4ef09949bdf6f759418a89e16a86ec61be37cde4f0a',
    (2, 'wide', 243):'59eb09f95c9e1b07f03bbc983bb2d117f4ca09d33f8bf8ea1ede5a47795c34ce',
    (2, 'negative', 243):'2666293ab3d6a95d8f29836a16e6866f248b223fc5b8193538f8ef457c0332a8',
    (2, 'unchanged', 51):'47aeabd2980a9383a46eb5a515e7f23cd79764599e8062140c343bac05b19951',
    (2, 'default_badvar', 179):'756b18b0bf9c0d86c8368a133b90c2285428374edeaca16b28517fbb26fc20e4',
    (2, 'missing_room', 51):'f5c6c0c1575e293e593cf280103b2edb3c19a5bf7e0fb2df1c41fcdd3b7626a6',
    (2, 'missing_actor', 51):'2878bb9e905772a477d95fbed6ba17e61c24676c83df849e11b6b628b6bb9041',
    (2, 'default', 51):'69cab21aa1f5836f2f7785d4e6a4cacfbeb1bb35351b89bbdeafe0679656c695',
    (2, 'default', 115):'42633a6c5399223567a4aa777136f2945b26891780b9c79df9f9cd50aa02b2a8',
    (2, 'default', 179):'38fa30058aac77f2980cd275c5b89d49d32c3c22c464e0b625ec2a7c45ca51d1',
    (2, 'default', 243):'11b9d3f3443e5351ffd6a9cd61edf33b95b4ba2329d2d6b83c1ca41dab678420',
    (2, 'default_zero', 243):'6fd8a2940eaeb99769962b158e1a0eaa771c1e87875eb7187b9c705e9822402e',
    (2, 'default_high', 243):'03cd0f7f332e766bbac347e065316c1e11444dd230b36051a9948c2f3efc84e0',
    (2, 'index_negative', 243):'707108ff99025997a2fca42106a4527f9dcaab676b1cb08a25854ddc60893fc2',
    (2, 'index_256', 243):'1282ca6a57c73049d29e38f1d17c927ee0312e28ccd4b2f8c5b533a80932b51f',
}

ROOM_LOAD_SAME_CATALOG_SHA256={
    (1, 'same0_direct'):'059054cff382f2821a43382fa00c0ab75da91c50410c8b7cd107dcb08702dde7',
    (1, 'same2_direct'):'3f66d7a6d8e3c8e620032193cffb2a4ce94257f5f0ce6848f240b9a04f54e110',
    (1, 'same0_var'):'1a463cc7a7a65588d014df852ef84d7117c92d69237abd45895886569320fcde',
    (1, 'same2_var'):'3ea754bbe35c8a02347aa206664f0db47fea52845de6dbd8f00778fc314a1190',
    (1, 'same2_var_zak'):'a574c7fcdc4e614142b8d442afc818c2f529ec1f1a6152edc77b62905281242d',
    (1, 'same255_direct'):'4405cc0d9f8f6680915b1263c00d7557ded722b6b98b55c3664845147202152c',
    (1, 'same255_var'):'e12a0e25d0f178c216f73917117beb5d774417fc68309d2c05742227824033f2',
    (1, 'already_redraw'):'474f840ca8222518c44ff5e05e6d9d008433dafc74df83511d57d211f4e64d9e',
    (1, 'different'):'0f08496ffc0efe61cdd0caaf587df99296051a3fe61759b74ca8adf88436bdd8',
    (1, 'different0'):'c5b13a28525fbe4d09773d6fbb983b9f00c759cae76212c995125f455e168980',
    (1, 'to_zero'):'07b050568109b43c95c10ae6fed2185c34fd256fdb902a1e2e5c43ec06ae96d0',
    (1, 'different_missing_room'):'72d57c3b704641b21d8330f7ffe99126bfe68231c45666a267117abfec175e83',
    (1, 'wide0'):'dd528f22c02573deadb43f44f28344a27b9b721fe0866e6c622cc44842f2a013',
    (1, 'wide2'):'d12df9e05a7e8784c00e4ae589a3f28f7233149d45d4a1bf8da057dd3dfa38b0',
    (1, 'negative'):'bf4fc3bdf72b951f39c4ca29be59d1a1615f87394a0820f7aaa124fc7edb271f',
    (1, 'missing_actor'):'c9417ca2f9e63f05b9faedf46d1f9fda6c5bbc77e44eee7070ec2a5b5abe6de1',
    (1, 'unknown_room'):'c987d7184b1c5256ac6adcb2c3257675407d4adf5773c087a323664f5909864d',
    (1, 'missing_room'):'97a5154c1bdf709c83a3720e41c60ec598fc3502035ff63df4621cdfe9900d38',
    (1, 'badvar'):'08fe7930289750aecd5198d24a01887dbc4b3b5fd8573c19ee7546301da39678',
    (2, 'same0_direct'):'5fa5acf097cd35b05d9acda2f6deec4a503a74eea9225caaba08de72e07426db',
    (2, 'same2_direct'):'526834a1a73f31e53f4d909f600d13062a843ac3565a22037d9f2fc5ec1367c4',
    (2, 'same0_var'):'7f1588562be3d08bfe4444f424956c927583c03c53d6b1ac5632101277608172',
    (2, 'same2_var'):'41215e20aef520a70252096d8dbbc867876c131dba4a75f6ca983cf2c657e7ba',
    (2, 'same2_var_zak'):'83a71167c14c29c0a76e08ec7b499418f2c144d96fd28f7249fdde4a14533302',
    (2, 'same255_direct'):'02d91d2bbf342a562a77901f5bc4bb82d5ad81eb80a70866c2edc8bd820b9343',
    (2, 'same255_var'):'88fa40cd176aba847404426f0db9e94c0b3c37105419b003bd094fdfcb678fb5',
    (2, 'already_redraw'):'9c7a6e57e50ddfe2851bfbe5fdc04050ac126249f82b74171c6c64bad8987731',
    (2, 'different'):'bc833813b6f3198876d6d666d0aed1094d97aacb5ebaabb392a76ece8d9fed5e',
    (2, 'different0'):'b8d379ff8c0cd90fb0b19435964dbcc07e204037a66f3c3943d0133c2e4e7cee',
    (2, 'to_zero'):'2f77c79f167df6adf405f25dc19e2be4579a1946022dea16bc7bc5465b86db9d',
    (2, 'different_missing_room'):'7878d8eb352cb75351ad7af84910230c5cb76fa879a5ce768da98c4d5403fc64',
    (2, 'wide0'):'0d567852cc9579cc1117bd3822459570aa020c18f22af2d63cb97f2ebfbf03a3',
    (2, 'wide2'):'a7cdc3aa310841426538f48746d1fae2fe486c393813e5323af3cb93b3147c94',
    (2, 'negative'):'ca0f8777434ce323f1090ba012145594df1af9400323f74fdea63a1fc68a8cbe',
    (2, 'missing_actor'):'3f8a70c424f386c8ab200cac74b32ee8827d8eb3c213f4c3809c19d0fd8d8b3f',
    (2, 'unknown_room'):'330db4e7a5203955d2a3033e9cc2e85e30740ede488d8d20c048560ed07264ba',
    (2, 'missing_room'):'b7133b2f7b83ab6f9c1bdf72b488c5ffd91e5c7abc77ecf8e17ea2b72ce9757b',
    (2, 'badvar'):'ae80e0bc3658b06a11e3a87ba7ac4ee27537a65474656b850c4068497b6282c5',
}

ROOM_LOAD_BRANCH_CATALOG_SHA256={
    (1, 1):'f9686372f521c3d4f625d37aca436a32b405977d5fdda3e19db36669bf176b5c',
    (1, 0):'2c153b3a2fb0d7f4c9d975cad65aa6d257c6ee08744b420d6166722d45a73734',
    (2, 1):'5af7c047ad7ac5f0b2b8db89cb59ca915b0b41325a624cdb849498bf5ebb2c05',
    (2, 0):'7c61404bb2144e98a110e5b9e5308040b225b9a9b7296c2361f2f7ed2565526f',
}
ROOM_DECODE_GOLDEN_SHA256='c132f01c48aa990b98349d55a3c999b244344c6f35c9f46235112cae85a9eef9'

@lru_cache(maxsize=1)
def _room_decode_golden():
    path=Path(__file__).with_name('room_decode_golden.json')
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=ROOM_DECODE_GOLDEN_SHA256:
        raise ValueError('room canonical decoder oracle hash differs from the pinned source output')
    data=json.loads(raw)
    if (data.get('schema')!='fdisbull-room-canonical-decode-golden-1' or
        data.get('source_checkout_head')!='5f01d3077317cabd4db734fadf20c934b4eea585' or
        data.get('reference_commit')!=REFERENCE):
        raise ValueError('room canonical decoder oracle is not for the pinned source candidate')
    result={}
    for record in data.get('records',[]):
        if type(record) is not dict or type(record.get('version')) is not int or not _room_color_hash(record.get('code_sha256')):
            raise ValueError('room canonical decoder oracle record is malformed')
        for insn in record.get('instructions',[]):
            if type(insn) is not dict or type(insn.get('pc')) is not int:
                raise ValueError('room canonical decoder oracle instruction is malformed')
            key=(record['version'],record['code_sha256'],insn['pc'])
            if key in result: raise ValueError('duplicate canonical room decoder oracle instruction')
            result[key]=insn
    return result

def _room_validate_decoded_args(item,row,code,digest):
    decoded=row.get('decoded') if type(row) is dict else None
    if type(decoded) is not dict or type(row.get('pc')) is not int:
        raise ValueError('room witness lacks canonical decoded instruction fields')
    if not _room_color_hash(digest) or sha256(code).hexdigest()!=digest:
        raise ValueError('room witness source digest differs from authored code')
    expected=_room_decode_golden().get((item['version'],digest,row['pc']))
    args=decoded.get('args')
    if (expected is None or type(args) is not list or
        any(type(arg) is not list or len(arg)!=3 or any(type(value) is not int for value in arg) for arg in args) or
        args!=expected.get('args') or decoded.get('handler')!=expected.get('handler') or
        decoded.get('op')!=expected.get('op') or
        ('fault' in decoded and
            (type(decoded.get('fault')) is not int or decoded.get('fault')!=expected.get('fault'))) or
        any(type(decoded.get(k)) is not int or decoded.get(k)!=expected.get(source_k)
            for k,source_k in (('size','size'),('next','next'),('branch','branch'),
                ('conditional','conditional'),('subop','subop'),('payload_pc','payload_pc'),
                ('payload_size','payload_size'),('handler_id','handler_id'))) or
        type(row.get('opcode')) is not int or row.get('opcode')!=expected.get('opcode')):
        raise ValueError('room decoded arguments differ from the canonical decoder output')

def _room_exactly_typed_equal(actual,expected):
    if type(actual) is not type(expected): return False
    if type(expected) is dict:
        return actual.keys()==expected.keys() and all(_room_exactly_typed_equal(actual[k],expected[k]) for k in expected)
    if type(expected) is list:
        return len(actual)==len(expected) and all(_room_exactly_typed_equal(a,b) for a,b in zip(actual,expected))
    if type(expected) in (int,bool,str): return actual==expected
    return actual==expected

def _room_load_expected_resolved(expected,item,pc,branch=False):
    if branch:
        return {0:[0,item['value']],4:[item['value'],1],10:[2],12:[],17:[]}.get(pc)
    name=expected['name']
    forms={
        'same0_direct':{0:[0]},'same2_direct':{0:[2]},'same0_var':{0:[0,0]},
        'same2_var':{0:[0,2]},'same2_var_zak':{0:[0,2]},'same255_direct':{0:[255]},
        'same255_var':{0:[0,255]},'already_redraw':{0:[2]},
        'wide0':{0:[0,32767],4:[32767,32767],8:[65534,2]},
        'wide2':{0:[0,32767],4:[32767,32767],8:[65534,4]},
        'negative':{0:[0,-1]}}
    if pc==expected.get('load_pc'):
        return [expected['target']]
    if expected['outcome']=='executed' and expected['code'][pc]==0:
        return []
    return forms.get(name,{}).get(pc)
ROOM_COLOR_PROGRAMS={
    ('alias',0x33):('330a0b0200','executed',3,0,5,2,[(0,4,0x33,46,'o2_roomOps'),(4,1,0,105,'o5_stopObjectCode')]),
    ('alias',0x73):('1a320a001a330b00730a330200','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0x73,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('alias',0xb3):('1a320a001a330b00b3320b0200','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xb3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('alias',0xf3):('1a320a001a330b00f332330200','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xf3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('default',0x33):('330a0b1f00','executed',3,0,5,2,[(0,4,0x33,46,'o2_roomOps'),(4,1,0,105,'o5_stopObjectCode')]),
    ('default',0x73):('1a320a001a330b00730a331f00','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0x73,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('default',0xb3):('1a320a001a330b00b3320b1f00','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xb3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('default',0xf3):('1a320a001a330b00f332331f00','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xf3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('wide',0xf3):('1a32ff7f5a32ff7f5a3203001a330b00f332330200','executed',3,0,21,6,[(0,4,0x1a,95,'o5_move'),(4,4,0x5a,3,'o2_add'),(8,4,0x5a,3,'o2_add'),(12,4,0x1a,95,'o5_move'),(16,4,0xf3,46,'o2_roomOps'),(20,1,0,105,'o5_stopObjectCode')]),
    ('negative',0xf3):('1a327fff1a330b00f332330200','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xf3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('unchanged',0x33):('330a0b0200','executed',3,0,5,2,[(0,4,0x33,46,'o2_roomOps'),(4,1,0,105,'o5_stopObjectCode')]),
    ('default_badvar',0xb3):('1a320a001a330b00b3ff0b1f00','fault',5,5,8,2,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move')]),
    ('missing_room',0x33):('330a0b0200','dependency',6,0,0,0,[]),
    ('missing_actor',0x33):('330a0b0200','dependency',6,0,0,0,[]),
    ('default_zero',0xf3):('1a320a001a330b00f332330000','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xf3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('default_high',0xf3):('1a320a001a330b00f33233e000','executed',3,0,13,4,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0xf3,46,'o2_roomOps'),(12,1,0,105,'o5_stopObjectCode')]),
    ('wide_b',0xf3):('1a320a001a33ff7f5a33ff7f5a330300f332330200','executed',3,0,21,6,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,4,0x5a,3,'o2_add'),(12,4,0x5a,3,'o2_add'),(16,4,0xf3,46,'o2_roomOps'),(20,1,0,105,'o5_stopObjectCode')]),
    ('index_negative',0xf3):('1a320a001a33fffff332330200','dependency',6,0,8,2,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move')]),
    ('index_256',0xf3):('1a320a001a330001f332330200','dependency',6,0,8,2,[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move')]),
}
ROOM_COLOR_PROGRAMS_BY_VERSION={
    1:{key:value for key,value in ROOM_COLOR_PROGRAMS.items() if key[0]!='index_negative' and key[0]!='index_256'},
    2:{key:value for key,value in ROOM_COLOR_PROGRAMS.items() if key[0]!='wide_b'},
}
ELEVATION_CASES=('direct_ff','direct_128','unchanged','unchanged_redraw','variable_value',
                 'variable_actor','both_variable','bad_actor_set','bad_actor_get',
                 'bad_actor_set_missing','bad_actor_get_missing','missing','get_initial',
                 'get_variable','get_actor0')
ELEVATION_CASE_EXPECTATION={
    'direct_ff':('3d01ff06280100','executed',3,0,7,3),
    'direct_128':('3d018006280100','executed',3,0,7,3),
    'unchanged':('3d010506280100','executed',3,0,7,3),
    'unchanged_redraw':('3d010506280100','executed',3,0,7,3),
    'variable_value':('1a3200017d013206280100','executed',3,0,11,4),
    'variable_actor':('1a320100bd327f06280100','executed',3,0,11,4),
    'both_variable':('1a3201001a337ffffd323306280100','executed',3,0,15,5),
    'bad_actor_set':('3dff0106280100','fault',5,6,0,0),
    'bad_actor_get':('0628ff00','fault',5,6,0,0),
    'bad_actor_set_missing':('3dff0106280100','fault',5,6,0,0),
    'bad_actor_get_missing':('0628ff00','fault',5,6,0,0),
    'missing':('3d010106280100','dependency',6,0,0,0),
    'get_initial':('06280100','executed',3,0,4,2),
    'get_variable':('1a32010086283200','executed',3,0,8,3),
    'get_actor0':('06280000','executed',3,0,4,2),
}
ELEVATION_BRANCH_CODE=bytes.fromhex('0628014828070007001e010b161804001e01636300')

def _elevation_program(schema,name=None,value=None):
    """Return authored bytes and the exact source path for an elevation case."""
    if schema==ELEVATION_BRANCH_SCHEMA:
        if value not in (7,8): raise ValueError('unknown elevation branch case')
        spans=([(0,3,0x06,18,'o2_getActorElevation'),
                (3,6,0x48,89,'o5_isEqual'),(9,4,0x1e,69,'o2_walkActorTo'),
                (13,3,0x18,93,'o5_jumpRelative'),(20,1,0,105,'o5_stopObjectCode')]
               if value==7 else
               [(0,3,0x06,18,'o2_getActorElevation'),
                (3,6,0x48,89,'o5_isEqual'),(16,4,0x1e,69,'o2_walkActorTo'),
                (20,1,0,105,'o5_stopObjectCode')])
        return {'code':ELEVATION_BRANCH_CODE,'outcome':'executed','status':3,'fault':0,
                'pc':len(ELEVATION_BRANCH_CODE),'retired':len(spans),'spans':spans,
                'branch_taken':value==8,'branch_frontier':16 if value==8 else 9}
    if name not in ELEVATION_CASE_EXPECTATION: raise ValueError('unknown elevation case')
    code_hex,outcome,status,fault,pc,retired=ELEVATION_CASE_EXPECTATION[name]
    code=bytes.fromhex(code_hex); spans=[]
    if name in ('direct_ff','direct_128','unchanged','unchanged_redraw'):
        spans=[(0,3,0x3d,47,'o2_setActorElevation'),(3,3,0x06,18,'o2_getActorElevation'),(6,1,0,105,'o5_stopObjectCode')]
    elif name=='variable_value':
        spans=[(0,4,0x1a,95,'o5_move'),(4,3,0x7d,47,'o2_setActorElevation'),(7,3,0x06,18,'o2_getActorElevation'),(10,1,0,105,'o5_stopObjectCode')]
    elif name=='variable_actor':
        spans=[(0,4,0x1a,95,'o5_move'),(4,3,0xbd,47,'o2_setActorElevation'),(7,3,0x06,18,'o2_getActorElevation'),(10,1,0,105,'o5_stopObjectCode')]
    elif name=='both_variable':
        spans=[(0,4,0x1a,95,'o5_move'),(4,4,0x1a,95,'o5_move'),(8,3,0xfd,47,'o2_setActorElevation'),(11,3,0x06,18,'o2_getActorElevation'),(14,1,0,105,'o5_stopObjectCode')]
    elif name in ('get_initial','get_actor0'):
        spans=[(0,3,0x06,18,'o2_getActorElevation'),(3,1,0,105,'o5_stopObjectCode')]
    elif name=='get_variable':
        spans=[(0,4,0x1a,95,'o5_move'),(4,3,0x86,18,'o2_getActorElevation'),(7,1,0,105,'o5_stopObjectCode')]
    return {'code':code,'outcome':outcome,'status':status,'fault':fault,
            'pc':pc,'retired':retired,'spans':spans}

def _elevation_context(item,schema):
    if schema==ELEVATION_NATIVE_SCHEMA:
        name=item.get('case')
        if name not in ELEVATION_CASE_EXPECTATION: raise ValueError('unknown elevation case')
        return name,_elevation_program(schema,name)
    value=item.get('value')
    if type(value) is not int or value not in (7,8): raise ValueError('unknown elevation branch value')
    return f'branch_value_{value}',_elevation_program(schema,value=value)

def _room_color_expected(version,name,opcode):
    if version not in ROOM_COLOR_PROGRAMS_BY_VERSION:
        raise ValueError('room-color profile mismatch')
    entry=ROOM_COLOR_PROGRAMS_BY_VERSION[version].get((name,opcode))
    if entry is None: raise ValueError('unknown room-color case or alias')
    code,outcome,status,fault,pc,retired,spans=entry
    return {'code':bytes.fromhex(code),'outcome':outcome,'status':status,'fault':fault,
            'pc':pc,'retired':retired,'spans':spans,
            'room_pc':len(bytes.fromhex(code))-5}

def _room_color_hash(value):
    return (type(value) is str and len(value)==64 and
            all(c in '0123456789abcdef' for c in value))

ROOM_SCENE_ACTORS_SHA256='32ed4eeb0901e5ea3a1239298d7e481729ebbe5aaa21ad7f7371a6d7d5115e10'

def _room_initial_state():
    state={k:0 for k in ('room_resource','room_object_count','palette_dirty_min','palette_dirty_max',
        'palette_changed_counter','entry_offset','exit_offset','full_redraw','screen_effect_flag',
        'new_effect','switch_effect','switch_effect2','shadow_present')}
    state.update(room_palette=list(range(256)),shadow_palette=[0]*256,
        main_top=[65535]+[0]*80,main_bottom=[0]*81)
    return state

def _room_color_expected_states(version,name):
    before=_room_initial_state();after=deepcopy(before)
    has_room=name not in ('default','default_zero','default_high','default_badvar','missing_room','missing_actor')
    a,b=10,11
    if name=='wide':a=65537
    elif name=='negative':a=-129
    elif name=='wide_b':b=65537
    elif name=='index_negative':b=-1
    elif name=='index_256':b=256
    if not has_room:return None,None,[],0
    if name=='unchanged':
        before['full_redraw']=1
        if version==1:before['room_palette'][0:3]=[255,a&255,b&255]
        else:before['room_palette'][b]=a&255
        after=deepcopy(before)
    elif name not in ('index_negative','index_256'):
        if version==1:after['room_palette'][0:3]=[255,a&255,b&255]
        else:after['room_palette'][b]=a&255
        after['full_redraw']=1
    events=[]
    for i,(old,new) in enumerate(zip(before['room_palette'],after['room_palette'])):
        if old!=new: events.append((4,i,old,new,'palette_entry'))
    if before['full_redraw']!=after['full_redraw']:
        events.append((5,0,before['full_redraw'],after['full_redraw'],'full_redraw'))
    generation=2 if name not in ('index_negative','index_256') else 1
    return before,after,events,generation

def _room_load_expected_state(redraw):
    state=_room_initial_state();state['full_redraw']=redraw
    return state

def _room_load_move(index,value):
    return bytes((0x1a,index))+int(value&0xffff).to_bytes(2,'little')

def _room_load_add(index,value):
    return bytes((0x5a,index))+int(value&0xffff).to_bytes(2,'little')

def _room_load_same_expected(name):
    current=0 if name in ('same0_direct','same0_var','different0','wide0') else 255 if name in ('same255_direct','same255_var') else 2
    target=current;prefix=b'';opcode=0x72
    if name in ('same0_var','same2_var','same2_var_zak','same255_var','wide0','wide2','negative','badvar'):
        opcode=0xf2
        if name in ('same2_var','same2_var_zak'): prefix=_room_load_move(50,2)
        elif name=='same255_var': prefix=_room_load_move(50,255)
        elif name=='wide0': prefix=_room_load_move(50,32767)+_room_load_add(50,32767)+_room_load_add(50,2);target=65536
        elif name=='wide2': prefix=_room_load_move(50,32767)+_room_load_add(50,32767)+_room_load_add(50,4);target=65538
        elif name=='negative': prefix=_room_load_move(50,-1);target=-1
    elif name in ('different','different_missing_room'): target=3
    elif name=='different0': target=1
    elif name=='to_zero': target=0
    pc=len(prefix)
    operand=255 if name=='badvar' else (50 if opcode==0xf2 else target)
    code=prefix+bytes((opcode,operand))+b'\0'
    if name=='badvar': outcome,status,fault,terminal_pc,retired='fault',5,5,pc,len(prefix)//4
    elif name in ('different','different0','to_zero','different_missing_room','wide0','wide2','negative',
                  'missing_actor','unknown_room','missing_room'):
        outcome,status,fault,terminal_pc,retired='dependency',6,0,pc,len(prefix)//4
        if name=='missing_actor' or name=='unknown_room': target=current
        if name=='missing_room': target=current
    else:
        outcome,status,fault,terminal_pc,retired='executed',3,0,len(code),len(prefix)//4+2
    spans=[];at=0
    while at<len(prefix):
        op=prefix[at];handler=(3,'o2_add') if op==0x5a else (95,'o5_move')
        spans.append((at,4,op,*handler));at+=4
    if outcome=='executed':
        spans.extend(((pc,2,opcode,94,'o5_loadRoom'),(pc+2,1,0,105,'o5_stopObjectCode')))
    expected={'name':name,'code':code,'current_room':current,'target':target,'opcode':opcode,
        'pc':terminal_pc,'retired':retired,'status':status,'fault':fault,'outcome':outcome,
        'spans':spans,'load_pc':pc,'redraw_before':int(name=='already_redraw')}
    return expected

def _room_load_same_graph(item,expected,digest):
    graph=item.get('graph');source=graph.get('source') if type(graph) is dict else None
    if (type(graph) is not dict or graph.get('schema')!='fdisbull-scumm-native-candidates-1' or
        type(source) is not dict or source.get('kind')!='view' or type(source.get('id')) is not int or source['id']!=1 or
        source.get('resource_sha256')!=digest or source.get('code_sha256')!=digest or
        type(source.get('body_offset')) is not int or source['body_offset']!=0 or
        type(source.get('body_size')) is not int or source['body_size']!=len(expected['code'])):
        raise ValueError('LOADROOM graph is not bound to its authored root source')
    nodes=graph.get('nodes')
    if type(nodes) is not list: raise ValueError('LOADROOM graph nodes are absent')
    node_pcs=[n.get('source',{}).get('pc') if type(n) is dict and type(n.get('source')) is dict else None for n in nodes]
    if len(node_pcs)!=len(set(node_pcs)): raise ValueError('duplicate LOADROOM graph node identity')
    target_node=next((n for n in nodes if type(n) is dict and type(n.get('source')) is dict and
                      n['source'].get('pc')==expected['load_pc']),None)
    target_ins=target_node.get('instruction') if type(target_node) is dict else None
    target_source=target_node.get('source') if type(target_node) is dict else None
    if (type(target_source) is not dict or target_source.get('kind')!='view' or
        type(target_source.get('id')) is not int or target_source['id']!=1 or target_source.get('code_sha256')!=digest or
        type(target_ins) is not dict or type(target_ins.get('opcode')) is not int or target_ins['opcode']!=expected['opcode'] or
        type(target_ins.get('handler_id')) is not int or target_ins['handler_id']!=94 or target_ins.get('handler')!='o5_loadRoom' or
        target_ins.get('size')!=2 or target_ins.get('bytes')!=expected['code'][expected['load_pc']:expected['load_pc']+2].hex()):
        raise ValueError('same-room graph target is not the authored LOADROOM instruction')
    for pc,size,opcode,hid,handler in expected['spans']:
        node=next((n for n in nodes if type(n) is dict and type(n.get('source')) is dict and n['source'].get('pc')==pc),None)
        ins=node.get('instruction') if type(node) is dict else None
        node_source=node.get('source') if type(node) is dict else None
        if (type(node_source) is not dict or node_source.get('kind')!='view' or
            type(node_source.get('id')) is not int or node_source['id']!=1 or node_source.get('code_sha256')!=digest or
            type(ins) is not dict or type(ins.get('opcode')) is not int or ins['opcode']!=opcode or
            type(ins.get('handler_id')) is not int or ins['handler_id']!=hid or
            ins.get('handler')!=handler or ins.get('size')!=size or
            ins.get('bytes')!=expected['code'][pc:pc+size].hex()):
            raise ValueError('LOADROOM graph differs from the authored retired prefix')
    candidates=graph.get('scene_candidates')
    if type(candidates) is not list: raise ValueError('LOADROOM graph candidates are absent')
    anchors=[]
    for c in candidates:
        a=c.get('anchor') if type(c) is dict else None
        if type(a) is dict and a.get('kind')=='view' and a.get('id')==1 and a.get('code_sha256')==digest:
            anchors.append(a.get('pc'))
    if expected['outcome']=='executed':
        if expected['load_pc'] not in anchors: raise ValueError('same-room graph omits LOADROOM candidate anchor')
    elif expected['name'] in ('different','different0','to_zero','different_missing_room','wide0','wide2','negative'):
        if expected['load_pc'] not in anchors: raise ValueError('transition graph omits LOADROOM candidate anchor')
    if len(anchors)!=len(set(anchors)): raise ValueError('duplicate LOADROOM candidate anchor')

def _room_load_branch_graph(item,digest):
    code=bytes.fromhex('1a28')+item['value'].to_bytes(2,'little')+bytes.fromhex('4828010005007202180200720300')
    graph=item.get('graph');source=graph.get('source') if type(graph) is dict else None
    if (type(graph) is not dict or graph.get('schema')!='fdisbull-scumm-native-candidates-1' or
        type(source) is not dict or source.get('kind')!='view' or type(source.get('id')) is not int or source['id']!=1 or
        source.get('resource_sha256')!=digest or source.get('code_sha256')!=digest or
        type(source.get('body_offset')) is not int or source['body_offset']!=0 or
        type(source.get('body_size')) is not int or source['body_size']!=len(code)):
        raise ValueError('branch LOADROOM graph is not bound to its root source')
    nodes=graph.get('nodes')
    if type(nodes) is not list: raise ValueError('branch LOADROOM graph nodes are absent')
    node_pcs=[n.get('source',{}).get('pc') if type(n) is dict and type(n.get('source')) is dict else None for n in nodes]
    if len(node_pcs)!=len(set(node_pcs)): raise ValueError('duplicate branch LOADROOM node identity')
    required={0:(0x1a,4,95,'o5_move'),4:(0x48,6,89,'o5_isEqual'),
              10:(0x72,2,94,'o5_loadRoom'),12:(0x18,3,93,'o5_jumpRelative'),
              15:(0x72,2,94,'o5_loadRoom'),17:(0,1,105,'o5_stopObjectCode')}
    for pc,(op,size,hid,handler) in required.items():
        n=next((n for n in nodes if type(n) is dict and type(n.get('source')) is dict and n['source'].get('pc')==pc),None)
        i=n.get('instruction') if type(n) is dict else None
        node_source=n.get('source') if type(n) is dict else None
        if (type(node_source) is not dict or node_source.get('kind')!='view' or
            type(node_source.get('id')) is not int or node_source['id']!=1 or node_source.get('code_sha256')!=digest or
            type(i) is not dict or type(i.get('opcode')) is not int or i['opcode']!=op or
            type(i.get('size')) is not int or i['size']!=size or
            type(i.get('handler_id')) is not int or i['handler_id']!=hid or i.get('handler')!=handler or
            i.get('bytes')!=code[pc:pc+size].hex()):
            raise ValueError('branch LOADROOM graph differs from authored source')
    anchors=[]
    for c in graph.get('scene_candidates',[]):
        a=c.get('anchor') if type(c) is dict else None
        if type(a) is dict and a.get('kind')=='view' and a.get('id')==1 and a.get('code_sha256')==digest:
            anchors.append(a.get('pc'))
    if not {10,15}.issubset(anchors): raise ValueError('branch graph omits one LOADROOM potential')
    if len(anchors)!=len(set(anchors)): raise ValueError('duplicate branch LOADROOM candidate')

def _room_load_validate_witnesses(item,expected,digest,branch=False):
    rows=item.get('witnesses');mask=item['mask']
    if type(rows) is not list or [r.get('sequence') if type(r) is dict else None for r in rows]!=list(range(1,len(rows)+1)):
        raise ValueError('LOADROOM witness sequence is incomplete')
    for row in rows:
        _room_validate_decoded_args(item,row,expected['code'],digest)
        if (type(row.get('generation')) is not int or row['generation']!=4 or
            type(row.get('tick')) is not int or row['tick']!=0):
            raise ValueError('LOADROOM witness generation or tick differs from the frozen native run')
    spans=expected['spans'];want0=spans if mask&1 else []
    ch0=[r for r in rows if r.get('channel')==0];ch1=[r for r in rows if r.get('channel')==1]
    if len(ch0)!=len(want0): raise ValueError('LOADROOM retired prefix differs from authored path')
    for row in rows:
        channel=row.get('channel')
        if (type(row.get('selected_mask')) is not int or row['selected_mask']!=mask or
            not (mask & (1<<channel)) or type(row.get('phase')) is not int or row['phase']!=0):
            raise ValueError('LOADROOM witness channel is not selected by the receipt mask')
    for ordinal,(row,span) in enumerate(zip(ch0,want0),1):
        pc,size,op,hid,handler=span;d=row.get('decoded');t=row.get('transfer');frontier=pc+size
        taken=False
        if branch and pc==4:
            taken=item['value']==0;frontier=15 if taken else 10
        elif branch and pc==12:
            taken=True;frontier=17
        if (row.get('channel')!=0 or type(row.get('pc')) is not int or row['pc']!=pc or
            type(row.get('opcode')) is not int or row['opcode']!=op or
            row.get('bytes')!=expected['code'][pc:pc+size].hex() or
            type(row.get('retired')) is not int or row['retired']!=ordinal or
            type(row.get('operation_id')) is not int or row['operation_id']!=ordinal or
            type(row.get('branch_taken')) is not bool or row['branch_taken'] is not taken or
            type(row.get('next_pc')) is not int or row['next_pc']!=frontier or
            type(d) is not dict or type(d.get('size')) is not int or d['size']!=size or
            type(d.get('next')) is not int or d['next']!=pc+size or
            type(d.get('handler_id')) is not int or d['handler_id']!=hid or d.get('handler')!=handler or
            type(d.get('branch')) is not int or type(d.get('conditional')) is not int or
            (branch and pc==4 and (d.get('branch')!=15 or d.get('conditional')!=1)) or
            (branch and pc==12 and (d.get('branch')!=17 or d.get('conditional')!=0)) or
            (not (branch and pc in (4,12)) and (d.get('branch')!=-1 or d.get('conditional')!=0))):
            raise ValueError('LOADROOM retirement does not match authored source/frontier')
        if (type(row.get('slot')) is not int or row['slot']!=0 or type(row.get('slot_generation')) is not int or row['slot_generation']!=0 or
            type(row.get('generation')) is not int or row['generation']<1 or
            type(t) is not dict or t.get('has_active') is not True or
            any(type(t.get(k)) is not int for k in ('active_kind','active_id','active_slot','active_generation','active_pc','active_slot_status','active_cpu_status')) or
            t.get('active_kind')!=3 or t.get('active_id')!=1 or t.get('active_hash')!=digest or
            t.get('active_slot')!=0 or t.get('active_generation')!=0 or t.get('active_pc')!=frontier or
            t.get('active_has_slot') is not False or t.get('active_slot_status')!=0 or
            t.get('active_cpu_status')!=(3 if op==0 else 1) or t.get('active_runnable') is not (op!=0) or
            t.get('has_caller') is not False): raise ValueError('LOADROOM transfer is not bound to root continuation')
        expected_resolved=_room_load_expected_resolved(expected,item,pc,branch)
        if expected_resolved is not None:
            resolved=row.get('resolved_signed')
            if (type(resolved) is not list or any(type(x) is not int for x in resolved) or
                resolved!=expected_resolved):
                raise ValueError('LOADROOM resolved operands differ from authored source values')
    if mask&2:
        channel0_by_pc={r['pc']:r for r in ch0}
        for row in ch1:
            pc=row.get('pc')
            expected_resolved=_room_load_expected_resolved(expected,item,pc,branch)
            resolved=row.get('resolved_signed')
            if (expected_resolved is None or type(resolved) is not list or
                any(type(value) is not int for value in resolved) or resolved!=expected_resolved):
                raise ValueError('LOADROOM SCENE resolved operands differ from authored source values')
            if mask&1:
                source=channel0_by_pc.get(pc)
                if source is None or source.get('resolved_signed')!=resolved:
                    raise ValueError('LOADROOM SCENE resolved operands differ from its DISASM witness')
    should_change=(expected['outcome']=='executed' and mask&2 and expected.get('redraw_before',0)==0)
    if not should_change and ch1: raise ValueError('unexpected LOADROOM SCENE event')
    if should_change:
        target=next((s for s in spans if s[3]==94),None)
        if target is None or len(ch1)!=1: raise ValueError('same-room redraw event is missing or duplicated')
        r=ch1[0];change=r.get('change');pc,size,op,hid,handler=target
        d=r.get('decoded');t=r.get('transfer')
        if (type(r.get('selected_mask')) is not int or r['selected_mask']!=mask or
            type(r.get('sequence')) is not int or r['sequence']!=rows.index(r)+1 or
            type(r.get('channel')) is not int or r['channel']!=1 or
            type(r.get('generation')) is not int or r['generation']<1 or
            type(r.get('phase')) is not int or r['phase']!=0 or
            type(r.get('pc')) is not int or r['pc']!=pc or type(r.get('opcode')) is not int or r['opcode']!=op or
            r.get('bytes')!=expected['code'][pc:pc+size].hex() or
            type(r.get('next_pc')) is not int or r['next_pc']!=pc+size or
            type(r.get('retired')) is not int or r['retired']!=next(i for i,s in enumerate(spans,1) if s[0]==pc) or
            type(d) is not dict or d.get('size')!=size or d.get('next')!=pc+size or
            d.get('branch')!=-1 or d.get('conditional')!=0 or d.get('handler_id')!=hid or d.get('handler')!=handler or
            type(t) is not dict or t.get('has_active') is not True or t.get('active_kind')!=3 or
            t.get('active_id')!=1 or t.get('active_hash')!=digest or t.get('active_slot')!=0 or
            t.get('active_generation')!=0 or t.get('active_pc')!=pc+size or t.get('active_has_slot') is not False or
            t.get('active_slot_status')!=0 or t.get('active_cpu_status')!=1 or t.get('active_runnable') is not True or
            t.get('has_caller') is not False or type(change) is not dict or
            change.get('domain')!='room' or type(change.get('field')) is not int or change['field']!=5 or
            type(change.get('subject')) is not int or change['subject']!=0 or
            type(change.get('value_kind')) is not int or change['value_kind']!=0 or
            change.get('field_name')!='full_redraw' or type(change.get('before')) is not int or change['before']!=0 or
            type(change.get('after')) is not int or change['after']!=1 or
            type(change.get('source_id')) is not int or change['source_id']!=0 or
            change.get('source_sha256')!=item.get('catalog_sha256') or
            type(r.get('scene_ordinal')) is not int or r.get('scene_total')!=1 or
            r.get('scene_staged')!=1 or r.get('scene_stored')!=1 or r.get('scene_truncated') is not False or
            type(r.get('scene_total')) is not int or type(r.get('scene_staged')) is not int or
            type(r.get('scene_stored')) is not int):
            raise ValueError('same-room redraw event is not bound to its authored source')

def _room_load_validate_scene(item,expected,digest,branch=False,context_snapshots=None):
    scene=item.get('scene')
    if scene is None:
        allowed=not branch and expected['name'] in ('different_missing_room','missing_actor','unknown_room','missing_room')
        if not allowed or item.get('witnesses'):
            raise ValueError('LOADROOM case lacks required bound scene snapshot')
        return
    if (type(scene) is not dict or scene.get('schema')!='fdisbull-scumm-room-scene-1' or
        type(scene.get('checkpoint')) is not dict or type(scene.get('room')) is not dict or
        scene['room'].get('schema')!='fdisbull-scumm-room-owned-snapshot-1'):
        raise ValueError('LOADROOM scene snapshot is malformed')
    checkpoint=scene['checkpoint'];room=scene['room'];state=room.get('state')
    terminal=(item['status'],item['retired'],item['pc'])
    if (type(checkpoint.get('epoch')) is not int or checkpoint['epoch']!=2 or
        type(checkpoint.get('control_generation')) is not int or checkpoint['control_generation']!=4):
        raise ValueError('LOADROOM checkpoint differs from the frozen authored run')
    if (type(checkpoint.get('view_id')) is not int or checkpoint['view_id']!=1 or
        any(type(checkpoint.get(k)) is not int for k in ('status','retired','pc')) or
        (checkpoint.get('status'),checkpoint.get('retired'),checkpoint.get('pc'))!=terminal):
        raise ValueError('LOADROOM scene checkpoint differs from native terminal')
    current=2 if branch else expected['current_room']
    expected_redraw=(1 if (branch and item['value']==1) or (not branch and expected['outcome']=='executed')
                     else expected.get('redraw_before',0))
    expected_state=_room_load_expected_state(expected_redraw)
    expected_generation=2 if expected['outcome']=='executed' else 1
    if (type(room.get('current_room')) is not int or room['current_room']!=current or
        type(room.get('room_generation')) is not int or room['room_generation']!=0 or
        type(state) is not dict or not _room_exactly_typed_equal(state,expected_state) or
        type(room.get('room_owned_sha256')) is not str or not _room_color_hash(room['room_owned_sha256'])):
        raise ValueError('LOADROOM room snapshot contradicts same-room outcome')
    catalog=item.get('catalog_sha256')
    if not _room_color_hash(catalog): raise ValueError('LOADROOM lacks canonical catalog identity')
    if _room_color_owned_digest(item['version'],2,expected_generation,catalog,expected_state)!=room['room_owned_sha256']:
        raise ValueError('LOADROOM room snapshot digest is not authenticated')
    actors=scene.get('actors')
    actor_ints=('id','sound','talk_color','speaking','anim_repeat','x','y','facing','target_facing',
        'room','moving','costume','generation','walkbox','walk_dest_box','walk_current_box',
        'walk_dest_x','walk_dest_y','walk_dest_dir','walk_point3_x')
    actor_bools=('visible','ignore_turns','need_redraw')
    if (type(actors) is not list or len(actors)!=3 or
        any(type(a) is not dict or any(type(a.get(k)) is not int for k in actor_ints) or
            any(type(a.get(k)) is not bool for k in actor_bools) for a in actors) or
        [a['id'] for a in actors]!=[0,1,2]):
        raise ValueError('LOADROOM scene actor snapshot is incomplete')
    actor_digest=sha256(json.dumps(actors,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if actor_digest!=ROOM_SCENE_ACTORS_SHA256:
        raise ValueError('LOADROOM actor snapshot differs from the frozen authored actor table')
    observed=scene.get('observed');obs=observed.get('observation') if type(observed) is dict else None
    rows=item['witnesses'];counts=[sum(r.get('channel')==ch for r in rows) for ch in (0,1)]
    if (type(observed) is not dict or observed.get('schema')!='fdisbull-scumm-composed-events-3-1' or
        type(obs) is not dict or type(obs.get('mask')) is not int or obs['mask']!=item['mask'] or
        type(obs.get('epoch')) is not int or obs['epoch']!=checkpoint['epoch'] or
        type(obs.get('control_generation')) is not int or obs['control_generation']!=checkpoint['control_generation'] or
        any(type(obs.get(k)) is not list or len(obs[k])!=2 or any(type(x) is not int or x<0 for x in obs[k])
            for k in ('eligible','stored','dropped')) or obs.get('eligible')!=obs.get('stored') or
        obs.get('stored')!=counts or obs.get('dropped')!=[0,0] or obs.get('exhausted') is not False or
        observed.get('witnesses')!=rows):
        raise ValueError('LOADROOM observation accounting is inconsistent')
    candidates=scene.get('scene_candidates')
    expected_pcs=([4,10,15,12] if branch else [expected['load_pc']])
    if type(candidates) is not list: raise ValueError('LOADROOM scene candidates are missing')
    candidate_pcs=[]
    for candidate in candidates:
        anchor=candidate.get('anchor') if type(candidate) is dict else None
        if (type(anchor) is not dict or anchor.get('kind')!='view' or type(anchor.get('id')) is not int or
            anchor['id']!=1 or anchor.get('code_sha256')!=digest or type(anchor.get('pc')) is not int):
            raise ValueError('LOADROOM scene candidate is not source-bound')
        candidate_pcs.append(anchor['pc'])
    if sorted(candidate_pcs)!=sorted(expected_pcs): raise ValueError('LOADROOM scene candidate anchors differ from authored paths')
    if context_snapshots is not None:
        key=('branch' if branch else expected['name'],item['version'],item.get('value'))
        snapshot=(room,actors,scene.get('scene_candidates'))
        old=context_snapshots.setdefault(key,snapshot)
        if old!=snapshot: raise ValueError('LOADROOM scene snapshot changes across masks')

def _room_color_owned_digest(version,epoch,generation,catalog,state):
    raw=bytearray(b'RMO1')
    raw.extend((version,1)) # RoomOwned SMALL_HEADER Classic profile 1
    raw.extend(struct.pack('<QQ',epoch,generation));raw.extend(catalog.encode('ascii'))
    for key in ('room_resource','room_object_count','palette_dirty_min','palette_dirty_max',
                'palette_changed_counter'):
        raw.extend(struct.pack('<i',state[key]))
    raw.extend(struct.pack('<II',state['entry_offset'],state['exit_offset']))
    raw.extend(bytes(state[key] for key in ('full_redraw','screen_effect_flag','new_effect',
                                             'switch_effect','switch_effect2','shadow_present')))
    raw.extend(bytes(state['room_palette']));raw.extend(bytes(state['shadow_palette']))
    for key in ('main_top','main_bottom'):
        for value in state[key]:raw.extend(struct.pack('<H',value))
    return sha256(raw).hexdigest()

def _room_color_validate_graph(item,expected,digest):
    graph=item.get('graph')
    if type(graph) is not dict or graph.get('schema')!='fdisbull-scumm-native-candidates-1':
        raise ValueError('room-color graph is missing its native candidate schema')
    source=graph.get('source')
    if (type(source) is not dict or source.get('kind')!='view' or
        type(source.get('id')) is not int or source['id']!=1 or
        source.get('resource_sha256')!=digest or source.get('code_sha256')!=digest or
        type(source.get('body_offset')) is not int or source['body_offset']!=0 or
        type(source.get('body_size')) is not int or source['body_size']!=len(expected['code'])):
        raise ValueError('room-color graph is not bound to its root source')
    nodes=graph.get('nodes')
    if type(nodes) is not list: raise ValueError('room-color graph nodes are missing')
    for pc,size,opcode,handler_id,handler in expected['spans']:
        node=next((n for n in nodes if type(n) is dict and
                   type(n.get('source')) is dict and n['source'].get('pc')==pc),None)
        ins=node.get('instruction') if type(node) is dict else None
        if (type(ins) is not dict or ins.get('opcode')!=opcode or
            ins.get('handler_id')!=handler_id or ins.get('handler')!=handler or
            ins.get('size')!=size or ins.get('bytes')!=expected['code'][pc:pc+size].hex()):
            raise ValueError('room-color graph differs from authored instruction path')
    target=expected['room_pc'];target_opcode=item['opcode'];target_size=4
    target_node=next((n for n in nodes if type(n) is dict and
                      type(n.get('source')) is dict and n['source'].get('pc')==target),None)
    target_ins=target_node.get('instruction') if type(target_node) is dict else None
    if (type(target_ins) is not dict or target_ins.get('opcode')!=target_opcode or
        target_ins.get('handler_id')!=46 or target_ins.get('handler')!='o2_roomOps' or
        target_ins.get('size')!=target_size or
        target_ins.get('bytes')!=expected['code'][target:target+target_size].hex()):
        raise ValueError('room-color graph lacks its exact room-operator node')
    candidates=graph.get('scene_candidates')
    if type(candidates) is not list: raise ValueError('room-color graph candidates are missing')
    anchored=[]
    for candidate in candidates:
        anchor=candidate.get('anchor') if type(candidate) is dict else None
        if (type(anchor) is dict and anchor.get('kind')=='view' and
            type(anchor.get('id')) is int and anchor.get('id')==1 and
            anchor.get('code_sha256')==digest and type(anchor.get('pc')) is int):
            anchored.append(anchor['pc'])
    no_scene={'default','default_zero','default_high','default_badvar'}
    if ((target not in anchored and not (item['case'] in no_scene and not anchored)) or
        len(anchored)!=len(set(anchored))):
        raise ValueError('room-color SCENE candidate is not anchored to its authored opcode')

def _room_color_validate_scene(item,expected,digest,channel_rows,context_snapshots):
    scene=item.get('scene')
    has_room=item['case'] not in ('default','default_zero','default_high','default_badvar','missing_room','missing_actor')
    if scene is None:
        if has_room or any(r['channel']==1 for r in item['witnesses']):
            raise ValueError('room-color stateful case lacks its bound SCENE snapshot')
        if any(r.get('scene_total')!=0 or r.get('scene_staged')!=0 or
               r.get('scene_stored')!=0 or r.get('scene_truncated') is not False
               for r in channel_rows):
            raise ValueError('room-color no-SCENE path reports unbound scene events')
        return
    if not has_room: raise ValueError('room-color case without room context carries a fabricated snapshot')
    if (type(scene) is not dict or scene.get('schema')!='fdisbull-scumm-room-scene-1' or
        type(scene.get('checkpoint')) is not dict or type(scene.get('room')) is not dict or
        scene['room'].get('schema')!='fdisbull-scumm-room-owned-snapshot-1'):
        raise ValueError('room-color receipt lacks the full room-owned SCENE snapshot')
    checkpoint=scene['checkpoint'];room=scene['room'];state=room.get('state')
    for key,want in (('epoch',None),('control_generation',None),('retired',item['retired']),
                     ('pc',expected['pc']),('status',item['status']),('view_id',1)):
        if type(checkpoint.get(key)) is not int or (want is not None and checkpoint[key]!=want):
            raise ValueError('room-color checkpoint differs from its execution terminal')
    if checkpoint['epoch']!=2 or checkpoint['control_generation']!=4:
        raise ValueError('room-color checkpoint differs from the frozen authored run')
    room_hash=room.get('room_owned_sha256')
    expected_before,expected_state,expected_events,expected_generation=_room_color_expected_states(item['version'],item['case'])
    if (not _room_color_hash(room_hash) or type(room.get('current_room')) is not int or
        room['current_room']!=2 or type(room.get('room_generation')) is not int or
        room['room_generation']!=0 or expected_state is None):
        raise ValueError('room-color snapshot has invalid room identity')
    scalar_keys=('room_resource','room_object_count','palette_dirty_min','palette_dirty_max',
                 'palette_changed_counter','entry_offset','exit_offset','full_redraw',
                 'screen_effect_flag','new_effect','switch_effect','switch_effect2','shadow_present')
    if (type(state) is not dict or any(type(state.get(k)) is not int for k in scalar_keys) or
        type(state.get('room_palette')) is not list or len(state['room_palette'])!=256 or
        any(type(x) is not int or not 0<=x<=255 for x in state['room_palette']) or
        type(state.get('shadow_palette')) is not list or len(state['shadow_palette'])!=256 or
        any(type(x) is not int or not 0<=x<=255 for x in state['shadow_palette']) or
        type(state.get('main_top')) is not list or len(state['main_top'])!=81 or
        any(type(x) is not int or not 0<=x<=65535 for x in state['main_top']) or
        type(state.get('main_bottom')) is not list or len(state['main_bottom'])!=81 or
        any(type(x) is not int or not 0<=x<=65535 for x in state['main_bottom'])):
        raise ValueError('room-color full room-owned state has invalid shape or values')
    if (any(not -(1<<31)<=state[k]<(1<<31) for k in scalar_keys[:5]) or
        any(not 0<=state[k]<=(1<<32)-1 for k in ('entry_offset','exit_offset')) or
        any(not 0<=state[k]<=255 for k in scalar_keys[7:]) or
        any(not 0<=value<=65535 for value in state['main_top']+state['main_bottom'])):
        raise ValueError('room-color room-owned scalar is outside its encoded width')
    if (state!=expected_state or _room_color_owned_digest(item['version'],2,expected_generation,
            item['catalog_sha256'],expected_state)!=room_hash):
        raise ValueError('room-color room-owned digest does not bind its full snapshot')
    actors=scene.get('actors')
    actor_ints=('id','sound','talk_color','speaking','anim_repeat','x','y','facing',
                'target_facing','room','moving','costume','generation','walkbox',
                'walk_dest_box','walk_current_box','walk_dest_x','walk_dest_y',
                'walk_dest_dir','walk_point3_x')
    actor_bools=('visible','ignore_turns','need_redraw')
    if (type(actors) is not list or len(actors)!=3 or
        any(type(a) is not dict or type(a.get('id')) is not int for a in actors) or
        [a['id'] for a in actors]!=[0,1,2] or
        any(any(type(a.get(k)) is not int for k in actor_ints) or
            any(type(a.get(k)) is not bool for k in actor_bools) for a in actors)):
        raise ValueError('room-color scene actor snapshot is incomplete')
    actor_digest=sha256(json.dumps(actors,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if actor_digest!=ROOM_SCENE_ACTORS_SHA256:
        raise ValueError('room-color actors differ from the frozen authored actor table')
    candidates=scene.get('scene_candidates')
    if type(candidates) is not list: raise ValueError('room-color scene candidate list is missing')
    scene_pcs=[]
    for candidate in candidates:
        anchor=candidate.get('anchor') if type(candidate) is dict else None
        if (type(anchor) is not dict or anchor.get('kind')!='view' or
            type(anchor.get('id')) is not int or anchor['id']!=1 or
            anchor.get('code_sha256')!=digest or type(anchor.get('pc')) is not int or
            anchor['pc']!=expected['room_pc']):
            raise ValueError('room-color snapshot candidate is not source-bound')
        scene_pcs.append(anchor['pc'])
    if scene_pcs!=[expected['room_pc']]:
        raise ValueError('room-color snapshot has duplicate or missing operation anchors')

    observed=scene.get('observed')
    observation=observed.get('observation') if type(observed) is dict else None
    if type(observed) is not dict or observed.get('schema')!='fdisbull-scumm-composed-events-3-1' or type(observation) is not dict:
        raise ValueError('room-color scene lacks composed observation accounting')
    counts=[sum(r['channel']==channel for r in item['witnesses']) for channel in (0,1)]
    eligible=observation.get('eligible');stored=observation.get('stored');dropped=observation.get('dropped')
    if (type(observation.get('mask')) is not int or observation['mask']!=item['mask'] or
        type(observation.get('epoch')) is not int or observation['epoch']!=checkpoint['epoch'] or
        type(observation.get('control_generation')) is not int or observation['control_generation']!=checkpoint['control_generation'] or
        any(type(a) is not list or len(a)!=2 or any(type(x) is not int or x<0 for x in a)
            for a in (eligible,stored,dropped)) or
        eligible!=stored or stored!=counts or dropped!=[0,0] or observation.get('exhausted') is not False or
        observed.get('witnesses')!=item['witnesses']):
        raise ValueError('room-color scene observation is incomplete or lossy')
    # Validate the actual SCENE deltas against the complete room snapshot.
    room_events=[r for r in item['witnesses'] if r['channel']==1]
    selected_events=expected_events if item['mask']&2 else []
    observed_events=[]
    operation_events={}
    for row in room_events:
        opid=row.get('operation_id');operation_events.setdefault(opid,[]).append(row)
    for opid,rows in operation_events.items():
        total=len(rows)
        if ([r.get('scene_ordinal') for r in rows]!=list(range(total)) or
            any(type(r.get('scene_ordinal')) is not int for r in rows)):
            raise ValueError('room-color SCENE row order is not canonical')
        for row in rows:
            if (type(row.get('scene_total')) is not int or row.get('scene_total')!=total or
                type(row.get('scene_staged')) is not int or row.get('scene_staged')!=total or
                type(row.get('scene_stored')) is not int or row.get('scene_stored')!=total or
                row.get('scene_truncated') is not False or type(row.get('retired')) is not int or
                row.get('retired')!=opid):
                raise ValueError('room-color SCENE operation accounting is inconsistent')
            change=row.get('change')
            if (type(change) is not dict or change.get('domain')!='room' or
                type(change.get('field')) is not int or type(change.get('subject')) is not int or
                type(change.get('value_kind')) is not int or change.get('value_kind')!=0 or
                type(change.get('source_id')) is not int or change.get('source_id')!=0 or
                change.get('source_sha256')!=item.get('catalog_sha256') or
                type(change.get('before')) is not int or type(change.get('after')) is not int):
                raise ValueError('room-color SCENE delta is not catalog-bound')
            if change.get('field_name')=='palette_entry':
                index=change.get('subject')
                if (change.get('field')!=4 or type(index) is not int or not 0<=index<256 or
                    not 0<=change['before']<=255 or not 0<=change['after']<=255 or
                    state['room_palette'][index]!=change['after']):
                    raise ValueError('room-color palette delta differs from the final snapshot')
            elif change.get('field_name')=='full_redraw':
                if (change.get('field')!=5 or change.get('subject')!=0 or
                    change.get('before') not in (0,1) or change.get('after')!=1 or
                    state['full_redraw']!=change['after']):
                    raise ValueError('room-color redraw delta differs from the final snapshot')
            else: raise ValueError('room-color SCENE delta has an unknown field')
            observed_events.append((change['field'],change['subject'],change['before'],change['after'],change['field_name']))
    if observed_events!=selected_events:
        raise ValueError('room-color SCENE deltas differ from the exact authored state transition')
    snapshot={'room':room,'actors':actors}
    skey=(item['version'],item['case'],item['opcode'])
    previous=context_snapshots.setdefault(skey,snapshot)
    if previous!=snapshot:
        raise ValueError('room-color bound room snapshot changes across masks')

def _room_color_validate_witnesses(item,expected,digest):
    rows=item['witnesses'];mask=item['mask'];code=expected['code'];version=item['version']
    if [r.get('sequence') if type(r) is dict else None for r in rows]!=list(range(1,len(rows)+1)):
        raise ValueError('room-color witness sequence is not complete and ordered')
    for row in rows:
        _room_validate_decoded_args(item,row,code,digest)
        if (type(row.get('generation')) is not int or row['generation']!=4 or
            type(row.get('tick')) is not int or row['tick']!=0):
            raise ValueError('room-color witness generation or tick differs from the frozen native run')
    by_pc={pc:(size,opcode,handler_id,handler) for pc,size,opcode,handler_id,handler in expected['spans']}
    channel0=[r for r in rows if r.get('channel')==0]
    channel1=[r for r in rows if r.get('channel')==1]
    want0=expected['spans'] if mask&1 else []
    if len(channel0)!=len(want0):
        raise ValueError('room-color channel-zero retirement count differs from the authored path')
    if item.get('outcome')=='executed' and mask&1:
        case=item['case']
        operands={'alias':[10,11,2],'wide':[65537,11,2],'negative':[-129,11,2],
                  'wide_b':[10,65537,2],'unchanged':[10,11,2],
                  'default':[10,11,31],'default_zero':[10,11,0],'default_high':[10,11,224]}.get(case)
        target_span=next((s for s in expected['spans'] if s[3]==46),None)
        if target_span is not None:
            row=next((r for r in channel0 if r.get('pc')==target_span[0]),None)
            if (row is None or type(row.get('resolved_signed')) is not list or
                any(type(x) is not int for x in row['resolved_signed']) or row['resolved_signed']!=operands):
                raise ValueError('room-color resolved operands differ from the authored source values')
    for index,(row,span) in enumerate(zip(channel0,want0)):
        pc,size,opcode,handler_id,handler=span
        decoded=row.get('decoded');transfer=row.get('transfer')
        frontier=pc+size
        if (row.get('pc')!=pc or row.get('opcode')!=opcode or
            row.get('bytes')!=code[pc:pc+size].hex() or row.get('next_pc')!=frontier or
            type(row.get('branch_taken')) is not bool or row.get('branch_taken') is not False or
            type(decoded) is not dict or decoded.get('size')!=size or decoded.get('next')!=frontier or
            decoded.get('branch')!=-1 or decoded.get('conditional')!=0 or
            decoded.get('handler_id')!=handler_id or decoded.get('handler')!=handler or
            row.get('retired')!=index+1 or row.get('operation_id')!=index+1):
            raise ValueError('room-color retirement differs from its authored instruction path')
        if (type(row.get('slot')) is not int or row['slot']!=0 or
            type(row.get('slot_generation')) is not int or row['slot_generation']!=0 or
            type(row.get('generation')) is not int or row['generation']<1 or
            type(row.get('phase')) is not int or row['phase']!=0 or
            type(transfer) is not dict or transfer.get('has_active') is not True or
            type(transfer.get('active_kind')) is not int or transfer['active_kind']!=3 or
            type(transfer.get('active_id')) is not int or transfer['active_id']!=1 or
            transfer.get('active_hash')!=digest or
            type(transfer.get('active_slot')) is not int or transfer['active_slot']!=0 or
            type(transfer.get('active_generation')) is not int or transfer['active_generation']!=0 or
            type(transfer.get('active_pc')) is not int or transfer['active_pc']!=frontier or
            transfer.get('active_has_slot') is not False or
            type(transfer.get('active_slot_status')) is not int or transfer['active_slot_status']!=0 or
            type(transfer.get('active_cpu_status')) is not int or
            transfer['active_cpu_status']!=(3 if opcode==0 else 1) or
            type(transfer.get('active_runnable')) is not bool or
            transfer['active_runnable'] is not (opcode!=0) or transfer.get('has_caller') is not False):
            raise ValueError('room-color retirement lacks isolated root transfer identity')
    room_span=next((s for s in expected['spans'] if s[3]==46),None)
    allowed_events=(bool(mask&2) and room_span is not None and expected['outcome']=='executed')
    if not allowed_events and channel1:
        raise ValueError('room-color scene rows exist outside the selected successful operation')
    if allowed_events:
        room_pc,size,opcode,handler_id,handler=room_span
        for index,row in enumerate(channel1):
            decoded=row.get('decoded');transfer=row.get('transfer')
            if (row.get('pc')!=room_pc or row.get('opcode')!=opcode or
                row.get('bytes')!=code[room_pc:room_pc+size].hex() or
                row.get('next_pc')!=room_pc+size or row.get('retired')!=expected['spans'].index(room_span)+1 or
                row.get('operation_id')!=row.get('retired') or row.get('scene_ordinal')!=index or
                row.get('scene_total')!=len(channel1) or row.get('scene_staged')!=len(channel1) or
                row.get('scene_stored')!=len(channel1) or row.get('scene_truncated') is not False or
                type(row.get('retired')) is not int or type(row.get('operation_id')) is not int or
                type(row.get('pc')) is not int or type(row.get('opcode')) is not int or
                type(decoded) is not dict or decoded.get('size')!=size or decoded.get('next')!=room_pc+size or
                decoded.get('branch')!=-1 or decoded.get('conditional')!=0 or
                decoded.get('handler_id')!=handler_id or decoded.get('handler')!=handler or
                type(transfer) is not dict or transfer.get('has_active') is not True or
                type(transfer.get('active_kind')) is not int or transfer.get('active_kind')!=3 or
                type(transfer.get('active_id')) is not int or transfer.get('active_id')!=1 or
                transfer.get('active_hash')!=digest or transfer.get('active_slot')!=0 or
                type(transfer.get('active_slot')) is not int or
                type(transfer.get('active_generation')) is not int or transfer.get('active_generation')!=0 or
                type(transfer.get('active_pc')) is not int or transfer.get('active_pc')!=room_pc+size or
                transfer.get('active_has_slot') is not False or transfer.get('has_caller') is not False):
                raise ValueError('room-color SCENE event is not bound to the retired room operation')
    expected_events=_room_color_expected_states(version,item['case'])[2] if expected['outcome']=='executed' else []
    expected_events=expected_events if mask&2 else []
    if len(channel1)!=len(expected_events):
        raise ValueError('room-color SCENE event count differs from the authored palette/redraw effects')
    if mask&2:
        operands={'alias':[10,11,2],'wide':[65537,11,2],'negative':[-129,11,2],
                  'wide_b':[10,65537,2],'unchanged':[10,11,2],
                  'default':[10,11,31],'default_zero':[10,11,0],'default_high':[10,11,224]}.get(item['case'])
        channel0_by_pc={r['pc']:r for r in channel0}
        for row in channel1:
            resolved=row.get('resolved_signed')
            if (row.get('pc')!=expected['room_pc'] or operands is None or
                type(resolved) is not list or any(type(value) is not int for value in resolved) or
                resolved!=operands):
                raise ValueError('room-color SCENE resolved operands differ from authored source values')
            if mask&1:
                source=channel0_by_pc.get(row['pc'])
                if source is None or source.get('resolved_signed')!=resolved:
                    raise ValueError('room-color SCENE resolved operands differ from its DISASM witness')
    room_ordinal=expected['spans'].index(room_span)+1 if room_span is not None else -1
    events_per_operation={room_ordinal:len(channel1)} if allowed_events else {}
    expected_order=[]
    for ordinal,(pc,size,opcode,handler_id,handler) in enumerate(expected['spans'],1):
        if mask&1: expected_order.append((0,pc))
        if allowed_events and ordinal==room_ordinal:
            expected_order.extend((1,pc) for _ in channel1)
    if [(r.get('channel'),r.get('pc')) for r in rows]!=expected_order:
        raise ValueError('room-color witness channels are not in native retirement/scene order')
    for row in rows:
        operation=row.get('operation_id');event_count=events_per_operation.get(operation,0)
        if (type(operation) is not int or row.get('scene_ordinal')!=(0 if row['channel']==0 else channel1.index(row)) or
            row.get('scene_total')!=event_count or row.get('scene_staged')!=event_count or
            row.get('scene_stored')!=event_count or row.get('scene_truncated') is not False):
            raise ValueError('room-color per-operation scene accounting is inconsistent')
    # Every record, including channel one, must be an explicitly selected,
    # ordered row for this immutable root script and the same decoded bytes.
    for row in rows:
        channel=row.get('channel')
        if (type(channel) is not int or channel not in (0,1) or not (mask & (1<<channel)) or
            type(row.get('selected_mask')) is not int or row['selected_mask']!=mask or
            type(row.get('phase')) is not int or row['phase']!=0 or
            type(row.get('generation')) is not int or row['generation']<1):
            raise ValueError('room-color witness channel selection or phase is invalid')
        source=row.get('source');pc=row.get('pc');blob=row.get('bytes');decoded=row.get('decoded')
        if (type(source) is not dict or type(source.get('version')) is not int or source['version']!=version or
            source.get('dialect')!=item['dialect'] or source.get('kind')!=3 or source.get('id')!=1 or
            source.get('code_sha256')!=digest or source.get('resource_sha256')!=digest or
            source.get('body_offset')!=0 or source.get('body_size')!=len(code) or
            source.get('resource_kind')!=0 or source.get('resource_id')!=0 or
            type(row.get('sequence')) is not int or type(row.get('retired')) is not int or
            type(row.get('operation_id')) is not int or type(row.get('slot')) is not int or
            type(row.get('slot_generation')) is not int or type(row.get('generation')) is not int or
            type(pc) is not int or pc not in by_pc or type(row.get('opcode')) is not int or type(blob) is not str or
            blob!=code[pc:pc+by_pc[pc][0]].hex() or row.get('opcode')!=by_pc[pc][1] or
            type(decoded) is not dict or type(decoded.get('size')) is not int or decoded.get('size')!=by_pc[pc][0] or
            decoded.get('handler_id')!=by_pc[pc][2] or decoded.get('handler')!=by_pc[pc][3]):
            raise ValueError('room-color witness source or decode identity is invalid')
    return channel0,channel1

def position_program(version, name, axis, variable):
    """Reconstruct the exact authored instruction bytes for one position case."""
    def move(index,value):
        return bytes((0x1a,index,value&255)) if version==0 else bytes((0x1a,index))+int(value&65535).to_bytes(2,'little')
    prefix=b''; operand=1 if name=='actor' else 0 if name in ('zero_no_actor','v0_actor0') else 7
    if name in ('negative_no_actor','wide_positive','v0_wide_no_actor'):
        variable=True
        if name=='negative_no_actor':
            prefix=move(50,1)+(bytes((0x3a,50,2)) if version==0 else bytes.fromhex('3a320200'))
        elif version==0:
            prefix=move(50,255)+bytes((0x5a,50,2))
        else:
            prefix=bytes.fromhex('1a32ff7f5a32ff7f5a320300')
        operand=50
    elif variable:
        prefix=move(50,operand);operand=50
    base,handler_id,handler=POSITION_OPCODE_HANDLER[(version,axis)]
    opcode=base|(0x80 if variable else 0);destination=255 if name=='bad_destination' else 40
    code=prefix+bytes((opcode,destination,operand))+b'\0'
    prefix_spans=[];pc=0
    while pc<len(prefix):
        op=prefix[pc];size=3 if version==0 else 4
        if op==0x3a: name_handler=(63,'o2_subtract')
        elif op==0x5a: name_handler=(3,'o2_add')
        else: name_handler=(95,'o5_move')
        prefix_spans.append((pc,size,op,*name_handler));pc+=size
    prefix_instructions=len(prefix_spans)
    expectation=POSITION_FAILURES.get(name,'executed')
    fault=5 if name=='bad_destination' else 6 if name=='v0_wide_no_actor' else 0
    retired=(prefix_instructions if expectation=='fault' and name=='v0_wide_no_actor' else
             0 if expectation!='executed' else prefix_instructions+2)
    result={'local':(9,28),'actor':(-7,9),'inventory':(-7,9),'v0_actor0':(7,-8),
            'zero_no_actor':(0,0),'negative_no_actor':(0,0),
            'inventory_offroom':(-1,-1),'notfound':(-1,-1),'wide_positive':(-1,-1)}.get(name)
    value=None if result is None else result[0 if axis=='x' else 1]
    spans=prefix_spans
    if expectation=='executed':spans += [(pc,3,opcode,handler_id,handler),(pc+3,1,0,105,'o5_stopObjectCode')]
    return {'code':code,'opcode':opcode,'query_pc':pc,'base_handler':(handler_id,handler),
            'expectation':expectation,'status':{'executed':3,'dependency':6,'fault':5}[expectation],
            'fault':fault,'retired':retired,'spans':spans,'result':value,
            'prefix_retired':prefix_instructions if expectation!='executed' else retired}

def witness_cases(receipt, binary_sha256, seen_cases):
    """Validate root-source retirement witnesses; foreign views are unsupported."""
    if binary_sha256 is None or receipt.get('binary_sha256')!=binary_sha256:
        raise ValueError('witness receipt requires exact binary')
    if type(receipt.get('cases')) is not list: raise ValueError('invalid witness cases')
    if receipt.get('schema') in V0_BITVARS_SCHEMAS:
        validate_v0_bitvars_receipt(receipt,binary_sha256)
    if receipt.get('schema') in ELEVATION_SCHEMAS and receipt.get('allow_partial_retirements') is True:
        raise ValueError('elevation receipts cannot authorize partial retirement credit')
    admission_count=0
    if receipt['schema']=='fdisbull-camera-native-1':
        admissions=receipt.get('admission_rejections')
        if type(admissions) is not list: raise ValueError('missing camera admission records')
        admission_keys=set()
        for item in admissions:
            if (type(item) is not dict or item.get('case')!='scroll_nonresident' or
                type(item.get('version')) is not int or item['version'] not in (1,2) or
                item.get('dialect')!='classic' or item.get('outcome')!='admission_rejected' or
                item.get('reason')!='SCUMM_FULL: geometry room resource unavailable' or item.get('passed') is not True):
                raise ValueError('invalid camera admission record')
            raw=item.get('code_hex')
            if (type(raw) is not str or not raw or len(raw)%2 or any(c not in '0123456789abcdef' for c in raw) or
                item.get('code_sha256')!=sha256(bytes.fromhex(raw)).hexdigest() or item['version'] in admission_keys):
                raise ValueError('invalid camera admission identity')
            admission_keys.add(item['version'])
    if receipt['schema'] in TEXT_PRINT_SCHEMAS:
        admissions=receipt.get('admission_rejections')
        if type(admissions) is not list or len(admissions)!=3:
            raise ValueError('missing PRINT profile admission records')
        admission_versions=set()
        for item in admissions:
            raw=item.get('code_hex') if type(item) is dict else None
            if (type(item) is not dict or item.get('case')!='invalid_profile' or
                type(item.get('version')) is not int or item['version'] not in (0,1,2) or
                item['version'] in admission_versions or item.get('dialect')!='classic' or
                item.get('outcome')!='admission_rejected' or
                item.get('reason')!='SCUMM_FULL: text conversion profile unavailable' or
                item.get('passed') is not True or type(raw) is not str or not raw or len(raw)%2 or
                any(c not in '0123456789abcdef' for c in raw) or
                bytes.fromhex(raw)!=bytes.fromhex('140141c2400000') or
                item.get('code_sha256')!=sha256(bytes.fromhex(raw)).hexdigest()):
                raise ValueError('invalid PRINT admission rejection')
            admission_versions.add(item['version'])
        if admission_versions!={0,1,2}:
            raise ValueError('PRINT admission profiles are incomplete')
        admission_count=len(admissions)
    if receipt['schema']=='fdisbull-text-print-native-2' and receipt.get('converted_controls') != [4,7]:
        raise ValueError('PRINT schema 2 lacks exact converted control profile')
    if receipt['schema']=='fdisbull-dialog-narrator-native-1':
        admissions=receipt.get('admission_rejections')
        if type(admissions) is not list or len(admissions)!=len(NARRATOR_ADMISSIONS):
            raise ValueError('missing narrator admission records')
        admission_names=set()
        for item in admissions:
            if type(item) is not dict:
                raise ValueError('invalid narrator admission record')
            name=item.get('case');raw=item.get('code_hex')
            if (name not in NARRATOR_ADMISSIONS or name in admission_names or
                item.get('version')!=2 or item.get('dialect')!='classic' or
                item.get('outcome')!='admission_rejected' or item.get('passed') is not True or
                item.get('reason')!=NARRATOR_ADMISSIONS[name] or raw!=NARRATOR_STANDARD.hex() or
                item.get('code_sha256')!=sha256(NARRATOR_STANDARD).hexdigest()):
                raise ValueError('invalid narrator admission identity')
            admission_names.add(name)
        if admission_names!=set(NARRATOR_ADMISSIONS):
            raise ValueError('narrator admission matrix is incomplete')
        admission_count=len(admissions)
        narrator_contexts=set()
    partial_allowed=receipt.get('allow_partial_retirements') is True
    observed=[]; state_tested=diagnostic=unsupported=foreign_count=0
    text_alias_retired=set();text_contexts=set();position_contexts=set()
    elevation_contexts=set();elevation_branch_contexts=set();elevation_catalogs={}
    room_color_contexts=set();room_color_catalogs={};room_color_snapshots={}
    room_load_same_contexts=set();room_load_same_catalogs={};room_load_same_snapshots={}
    room_load_branch_contexts=set();room_load_branch_snapshots={};room_load_branch_catalogs={}
    for item in receipt['cases']:
        if type(item) is not dict: raise ValueError('invalid witness case')
        version,mask,dialect=item.get('version'),item.get('mask'),item.get('dialect')
        code_hex=item.get('code_hex'); name=item.get('case'); witnesses=item.get('witnesses')
        if receipt['schema']==ROOM_LOAD_BRANCH_SCHEMA:
            if type(item.get('value')) is not int or item['value'] not in (0,1):
                raise ValueError('invalid LOADROOM branch value')
            name=f'room_branch_{item["value"]}'
        if receipt['schema']==ELEVATION_BRANCH_SCHEMA:
            value=item.get('value')
            if type(value) is not int or value not in (7,8):
                raise ValueError('invalid elevation branch value')
            name=f'branch_value_{value}'
        if (type(name) is not str or not name or type(version) is not int or version not in (0,1,2) or
            type(mask) is not int or mask not in MASKS or dialect not in DIALECTS or
            type(code_hex) is not str or not code_hex or len(code_hex)%2 or
            any(c not in '0123456789abcdef' for c in code_hex) or type(witnesses) is not list or
            (receipt['schema'] not in V0_BITVARS_SCHEMAS and item.get('passed') is not True)):
            raise ValueError('invalid witness case identity')
        if receipt['schema'] in ELEVATION_SCHEMAS:
            if version not in (1,2) or dialect!='classic':
                raise ValueError('elevation receipt profile mismatch')
            context=((version,name,mask) if receipt['schema']==ELEVATION_NATIVE_SCHEMA
                     else (version,item['value'],mask))
            contexts=(elevation_contexts if receipt['schema']==ELEVATION_NATIVE_SCHEMA
                      else elevation_branch_contexts)
            if context in contexts: raise ValueError('duplicate elevation context')
            contexts.add(context)
            expected=_elevation_program(receipt['schema'],name if receipt['schema']==ELEVATION_NATIVE_SCHEMA else None,
                None if receipt['schema']==ELEVATION_NATIVE_SCHEMA else item['value'])
            terminal=(item.get('status'),item.get('fault'),item.get('retired'))
            expected_terminal=(expected['status'],expected['fault'],expected['retired'])
            if (code_hex!=expected['code'].hex() or item.get('outcome')!=expected['outcome'] or
                terminal!=expected_terminal or
                (receipt['schema']==ELEVATION_NATIVE_SCHEMA and item.get('pc')!=expected['pc'])):
                raise ValueError('elevation case differs from authored bytes or terminal')
        if receipt['schema']==ROOM_COLOR_SCHEMA:
            opcode=item.get('opcode')
            if version not in (1,2) or dialect!='classic' or type(opcode) is not int or not 0<=opcode<=255:
                raise ValueError('room-color receipt profile or opcode mismatch')
            expected_room=_room_color_expected(version,name,opcode)
            context=(version,name,opcode,mask)
            if context in room_color_contexts: raise ValueError('duplicate room-color context')
            room_color_contexts.add(context)
            if (code_hex!=expected_room['code'].hex() or item.get('outcome')!=expected_room['outcome'] or
                (item.get('status'),item.get('fault'),item.get('retired'))!=
                (expected_room['status'],expected_room['fault'],expected_room['retired']) or
                type(item.get('pc')) is not int or item['pc']!=expected_room['pc']):
                raise ValueError('room-color case differs from the authored byte program or terminal')
            if not _room_color_hash(item.get('catalog_sha256')):
                raise ValueError('room-color context lacks a canonical catalog identity')
            if item['catalog_sha256']!=ROOM_COLOR_CATALOG_SHA256.get((version,name,opcode)):
                raise ValueError('room-color catalog differs from the frozen authored input')
            catalog_key=(version,name,opcode)
            previous_catalog=room_color_catalogs.setdefault(catalog_key,item['catalog_sha256'])
            if previous_catalog!=item['catalog_sha256']:
                raise ValueError('room-color catalog identity changes across observation masks')
        if receipt['schema']==ROOM_LOAD_SAME_SCHEMA:
            if version not in (1,2) or dialect!='classic' or name not in ROOM_LOAD_SAME_CASES:
                raise ValueError('same-room LOADROOM profile or case mismatch')
            expected_room_load=_room_load_same_expected(name)
            context=(version,name,mask)
            if context in room_load_same_contexts: raise ValueError('duplicate same-room LOADROOM context')
            room_load_same_contexts.add(context)
            terminal=(item.get('status'),item.get('fault'),item.get('pc'),item.get('retired'))
            wanted=(expected_room_load['status'],expected_room_load['fault'],expected_room_load['pc'],expected_room_load['retired'])
            if (any(type(item.get(k)) is not int for k in ('status','fault','pc','retired','opcode')) or
                code_hex!=expected_room_load['code'].hex() or item.get('opcode')!=expected_room_load['opcode'] or
                item.get('outcome')!=expected_room_load['outcome'] or terminal!=wanted or
                type(item.get('current_room')) is not int or item['current_room']!=expected_room_load['current_room'] or
                type(item.get('resolved_target')) is not int or item['resolved_target']!=expected_room_load['target'] or
                item.get('game')!=('zak' if name=='same2_var_zak' else 'maniac')):
                raise ValueError('same-room LOADROOM case differs from authored bytes or terminal')
            if not _room_color_hash(item.get('catalog_sha256')):
                raise ValueError('same-room LOADROOM lacks canonical catalog identity')
            if item['catalog_sha256']!=ROOM_LOAD_SAME_CATALOG_SHA256.get((version,name)):
                raise ValueError('same-room LOADROOM catalog differs from the frozen authored input')
            key=(version,name)
            old=room_load_same_catalogs.setdefault(key,item['catalog_sha256'])
            if old!=item['catalog_sha256']: raise ValueError('same-room catalog changes across masks')
        if receipt['schema']==ROOM_LOAD_BRANCH_SCHEMA:
            if version not in (1,2) or dialect!='classic': raise ValueError('branch LOADROOM profile mismatch')
            value=item['value']; branch_code=(bytes.fromhex('1a28')+value.to_bytes(2,'little')+
                bytes.fromhex('4828010005007202180200720300'))
            expected_room_load={'code':branch_code,'value':value,
                'outcome':'executed' if value==1 else 'dependency','status':3 if value==1 else 6,
                'fault':0,'pc':18 if value==1 else 15,'retired':5 if value==1 else 2,
                'spans':([(0,4,0x1a,95,'o5_move'),(4,6,0x48,89,'o5_isEqual'),
                          (10,2,0x72,94,'o5_loadRoom'),(12,3,0x18,93,'o5_jumpRelative'),
                          (17,1,0,105,'o5_stopObjectCode')]
                         if value==1 else [(0,4,0x1a,95,'o5_move'),(4,6,0x48,89,'o5_isEqual')])}
            context=(version,value,mask)
            if context in room_load_branch_contexts: raise ValueError('duplicate branch LOADROOM context')
            room_load_branch_contexts.add(context)
            if (any(type(item.get(k)) is not int for k in ('status','fault','pc','retired')) or
                code_hex!=branch_code.hex() or item.get('outcome')!=expected_room_load['outcome'] or
                (item.get('status'),item.get('fault'),item.get('pc'),item.get('retired'))!=
                    (expected_room_load['status'],0,expected_room_load['pc'],expected_room_load['retired'])):
                raise ValueError('branch LOADROOM case differs from authored bytes or terminal')
            if not _room_color_hash(item.get('catalog_sha256')):
                raise ValueError('branch LOADROOM lacks canonical catalog identity')
            if item['catalog_sha256']!=ROOM_LOAD_BRANCH_CATALOG_SHA256.get((version,value)):
                raise ValueError('branch LOADROOM catalog differs from the frozen authored input')
            key=(version,value)
            previous=room_load_branch_catalogs.setdefault(key,item['catalog_sha256'])
            if previous!=item['catalog_sha256']: raise ValueError('branch LOADROOM catalog changes across masks')
        if receipt['schema']=='fdisbull-object-v1-native-1' and (version!=1 or dialect!='classic'):
            raise ValueError('v1 object receipt profile mismatch')
        if receipt['schema']=='fdisbull-object-inventory-native-1' and (version not in (1,2) or dialect!='classic'):
            raise ValueError('object inventory receipt profile mismatch')
        if receipt['schema'] in TEXT_PRINT_SCHEMAS and dialect!='classic':
            raise ValueError('PRINT receipt dialect mismatch')
        if receipt['schema'] in TEXT_PRINT_SCHEMAS:
            case_matrix=TEXT_PRINT_CASES_BY_SCHEMA[receipt['schema']]
            if name not in case_matrix[version]: raise ValueError('unknown PRINT receipt case')
            context=(version,name,mask)
            if context in text_contexts: raise ValueError('duplicate PRINT context')
            text_contexts.add(context)
            expected_outcome=case_matrix[version][name]
            expected_terminal={'executed':(3,0),'dependency':(6,0),'fault':(5,6 if name=='bad_actor' else 2)}[expected_outcome]
            if item.get('outcome')!=expected_outcome or (item.get('status'),item.get('fault'))!=expected_terminal:
                raise ValueError('PRINT case has unexpected terminal classification')
            if receipt['schema']=='fdisbull-text-print-native-2' and name=='control' and code_hex!=TEXT_PRINT_CONTROL_CODE.hex():
                raise ValueError('PRINT schema 2 control source bytes differ from authored profile')
        if receipt['schema']=='fdisbull-object-position-native-1':
            axis=item.get('axis')
            if dialect!='classic' or axis not in ('x','y') or name not in POSITION_CASES[version]:
                raise ValueError('object-position profile or case mismatch')
            if type(item.get('opcode')) is not int:
                raise ValueError('object-position case lacks opcode identity')
            variable=int(item['opcode'] & 0x80 != 0)
            if variable not in POSITION_CASES[version][name]:
                raise ValueError('object-position operand form is not in authored matrix')
            context=(version,name,axis,variable,mask)
            if context in position_contexts:
                raise ValueError('duplicate object-position context')
            position_contexts.add(context)
            expected=position_program(version,name,axis,bool(variable))
            expected_terminal=(expected['status'],expected['fault'],expected['retired'])
            if (code_hex!=expected['code'].hex() or item['opcode']!=expected['opcode'] or
                item.get('outcome')!=expected['expectation'] or
                (item.get('status'),item.get('fault'),item.get('retired'))!=expected_terminal):
                raise ValueError('object-position case differs from authored bytes or terminal')
        if receipt['schema']=='fdisbull-dialog-narrator-native-1':
            context=(version,name,mask)
            if context not in NARRATOR_CONTEXTS or context in narrator_contexts or dialect!='classic':
                raise ValueError('unknown or duplicate narrator context')
            narrator_contexts.add(context)
            expected_code=NARRATOR_CODES[(version,name)]
            expected_outcome='dependency' if name=='main_screen' else 'executed'
            expected_terminal=(6,0) if expected_outcome=='dependency' else (3,0)
            expected_retired=2 if name=='main_screen' else 4
            if (code_hex!=expected_code.hex() or item.get('outcome')!=expected_outcome or
                (item.get('status'),item.get('fault'))!=expected_terminal or
                item.get('retired')!=expected_retired):
                raise ValueError('narrator case differs from authored expectation')
            if name=='long_loss':
                if item.get('history_complete') is not False or mask!=3:
                    raise ValueError('long_loss must remain explicitly incomplete')
            elif 'history_complete' in item and item['history_complete'] is not True:
                raise ValueError('unexpected incomplete narrator history')
        if receipt['schema']=='fdisbull-ui-follow-v0-native-1' and (version!=0 or dialect!='classic'):
            raise ValueError('v0 follow receipt profile mismatch')
        code=bytes.fromhex(code_hex); digest=sha256(code).hexdigest()
        if item.get('code_sha256')!=digest: raise ValueError('witness case code mismatch')
        if receipt['schema']==ROOM_COLOR_SCHEMA:
            _room_color_validate_graph(item,expected_room,digest)
        if receipt['schema']==ROOM_LOAD_SAME_SCHEMA:
            _room_load_same_graph(item,expected_room_load,digest)
        if receipt['schema']==ROOM_LOAD_BRANCH_SCHEMA:
            _room_load_branch_graph(item,digest)
        token=(receipt['schema'],name,version,dialect,mask,digest,item.get('opcode'))
        if token in seen_cases: raise ValueError('duplicate witness case')
        seen_cases.add(token)
        if receipt['schema']=='fdisbull-scumm-moving-native-1':
            if type(item.get('executed')) is not bool: raise ValueError('invalid moving outcome')
            executed=item['executed']
        else:
            if item.get('outcome') not in ('executed','fault','dependency'): raise ValueError('invalid witness outcome')
            executed=item['outcome']=='executed'
        if receipt['schema']!='fdisbull-scumm-moving-native-1' and (type(item.get('retired')) is not int or item['retired']<0):
            raise ValueError('missing or invalid retirement count')
        elevation_scene=None; elevation_checkpoint=None; elevation_observation=None
        if receipt['schema'] in ELEVATION_SCHEMAS:
            elevation_scene=item.get('scene')
            if elevation_scene is None:
                if executed: raise ValueError('successful elevation case lacks bound scene snapshot')
                if witnesses: raise ValueError('elevation diagnostic without scene cannot carry witnesses')
            else:
                if (type(elevation_scene) is not dict or
                    elevation_scene.get('schema')!='fdisbull-scumm-elevation-scene-1' or
                    type(elevation_scene.get('catalog_sha256')) is not str or
                    len(elevation_scene['catalog_sha256'])!=64 or
                    any(c not in '0123456789abcdef' for c in elevation_scene['catalog_sha256'])):
                    raise ValueError('elevation scene lacks its bound schema/catalog digest')
                elevation_checkpoint=elevation_scene.get('checkpoint')
                observed_scene=elevation_scene.get('observed')
                if (type(elevation_checkpoint) is not dict or type(observed_scene) is not dict or
                    observed_scene.get('schema')!='fdisbull-scumm-composed-events-3-1'):
                    raise ValueError('elevation scene checkpoint or observation schema is invalid')
                elevation_observation=observed_scene.get('observation')
                for key in ('epoch','control_generation','retired','pc','status','view_id'):
                    if type(elevation_checkpoint.get(key)) is not int:
                        raise ValueError('elevation scene checkpoint has an invalid '+key)
                expected_program=_elevation_program(receipt['schema'],
                    item.get('case') if receipt['schema']==ELEVATION_NATIVE_SCHEMA else None,
                    None if receipt['schema']==ELEVATION_NATIVE_SCHEMA else item.get('value'))
                if (elevation_checkpoint['epoch']<1 or elevation_checkpoint['control_generation']<1 or
                    elevation_checkpoint['retired']!=item.get('retired') or
                    elevation_checkpoint['pc']!=expected_program['pc'] or
                    elevation_checkpoint['status']!=item.get('status') or
                    elevation_checkpoint['view_id']!=1):
                    raise ValueError('elevation checkpoint differs from its source terminal')
                catalog_key=(version,digest,name)
                previous_catalog=elevation_catalogs.setdefault(catalog_key,elevation_scene['catalog_sha256'])
                if previous_catalog!=elevation_scene['catalog_sha256']:
                    raise ValueError('elevation catalog digest changes across observation masks')
                if 'fault' in elevation_checkpoint and (type(elevation_checkpoint['fault']) is not int or
                                                         elevation_checkpoint['fault']!=item.get('fault')):
                    raise ValueError('elevation checkpoint fault differs from its source terminal')
                if (type(elevation_observation) is not dict or
                    type(elevation_observation.get('epoch')) is not int or
                    elevation_observation['epoch']!=elevation_checkpoint['epoch'] or
                    type(elevation_observation.get('control_generation')) is not int or
                    elevation_observation['control_generation']!=elevation_checkpoint['control_generation']):
                    raise ValueError('elevation checkpoint is not bound to observation epoch/generation')
                actors=elevation_scene.get('actors')
                if (type(actors) is not list or len(actors)!=3 or
                    any(type(actor) is not dict or type(actor.get('id')) is not int
                        for actor in actors) or [actor['id'] for actor in actors]!=[0,1,2]):
                    raise ValueError('elevation scene actor snapshot is incomplete')
                if receipt['schema']==ELEVATION_NATIVE_SCHEMA:
                    values=item.get('elevation')
                    if (type(values) is not list or len(values)!=3 or
                        any(type(x) is not int for x in values) or
                        any(type(actor.get('elevation')) is not int for actor in actors) or
                        [actor.get('elevation') for actor in actors]!=values):
                        raise ValueError('elevation scene actor values differ from case result')
                else:
                    expected_xy=(11,22) if item['value']==7 else (99,99)
                    actor=actors[1]
                    if (type(actor.get('elevation')) is not int or actor['elevation']!=item['value'] or
                        type(actor.get('x')) is not int or type(actor.get('y')) is not int or
                        (actor['x'],actor['y'])!=expected_xy):
                        raise ValueError('elevation scene actor state differs from authored branch')
                candidates=elevation_scene.get('scene_candidates')
                if type(candidates) is not list or not candidates:
                    raise ValueError('elevation scene candidates are missing')
                candidate_pcs=[]
                for candidate in candidates:
                    anchor=candidate.get('anchor') if type(candidate) is dict else None
                    if (type(anchor) is not dict or anchor.get('kind')!='view' or
                        type(anchor.get('id')) is not int or anchor['id']!=1 or
                        anchor.get('code_sha256')!=digest or type(anchor.get('pc')) is not int or
                        not 0<=anchor['pc']<len(code)):
                        raise ValueError('elevation scene candidate is not bound to the root view')
                    candidate_pcs.append(anchor['pc'])
                if len(candidate_pcs)!=len(set(candidate_pcs)):
                    raise ValueError('elevation scene candidates have duplicate anchors')
                if receipt['schema']==ELEVATION_BRANCH_SCHEMA and set(candidate_pcs)!={0,3,9,13,16}:
                    raise ValueError('elevation scene does not retain both authored branch candidates')
        if receipt['schema']=='fdisbull-object-inventory-native-1':
            terminal=item.get('expected_terminal')
            if (type(terminal) is not list or len(terminal)!=4 or
                any(type(value) is not int for value in terminal) or
                terminal[0] != item.get('status') or terminal[1] != item.get('fault') or
                terminal[3] != item.get('retired') or
                type(item.get('opcode')) is not int or not 0<=item['opcode']<=255):
                raise ValueError('owner/pickup terminal or opcode assertion mismatch')
            if executed and item.get('semantic_result') not in ('changed','no_op'):
                raise ValueError('executed owner/pickup lacks semantic result')
            if not executed and item.get('semantic_result') not in ('fault','pending'):
                raise ValueError('non-executed owner/pickup has invalid semantic result')
            if item.get('outcome')=='fault' and (item['status']!=5 or item['fault']==0 or item['retired']>0 and terminal[2]<=0):
                raise ValueError('owner/pickup fault terminal mismatch')
            if item.get('outcome')=='dependency' and (item['status']!=6 or item['fault']!=0 or item['retired']!=0 or terminal[2]!=0):
                raise ValueError('owner/pickup dependency must be atomic at the original PC')
        if receipt['schema'] in TEXT_PRINT_SCHEMAS:
            if type(item.get('status')) is not int or type(item.get('fault')) is not int:
                raise ValueError('PRINT receipt lacks terminal status')
            if item.get('outcome')=='executed' and (item['status']!=3 or item['fault']!=0):
                raise ValueError('executed PRINT has invalid terminal status')
            if item.get('outcome')=='dependency' and (item['status']!=6 or item['fault']!=0):
                raise ValueError('PRINT dependency has invalid terminal status')
            if item.get('outcome')=='fault' and (item['status']!=5 or item['fault'] not in (2,6)):
                raise ValueError('PRINT fault has invalid terminal status')
        success_status=4 if receipt['schema'] in ('fdisbull-ui-follow-native-1','fdisbull-ui-follow-v0-native-1') else 3
        if executed and receipt['schema']!='fdisbull-scumm-moving-native-1' and (type(item.get('status')) is not int or item['status']!=success_status):
            raise ValueError('executed outcome lacks successful status')
        for key in ('status','fault'):
            if key in item and type(item[key]) is not int: raise ValueError('invalid terminal status')
        if executed and (('status' in item and item['status']!=success_status) or ('fault' in item and item['fault']!=0)):
            raise ValueError('executed outcome contradicts terminal state')
        sequences=set(); retired=[]; foreign=False; ordinal=0; last_retired=0
        for witness_index,row in enumerate(witnesses):
            if type(row) is not dict or type(row.get('sequence')) is not int or row['sequence']<1 or row['sequence'] in sequences:
                raise ValueError('duplicate or invalid witness sequence')
            sequences.add(row['sequence'])
            if type(row.get('channel')) is not int or row['channel'] not in (0,1): raise ValueError('invalid witness channel')
            if receipt['schema'] in ELEVATION_SCHEMAS and (
                row['sequence']!=witness_index+1 or type(row.get('selected_mask')) is not int or
                row['selected_mask']!=mask or not (mask & (1<<row['channel'])) or
                type(row.get('phase')) is not int or row['phase']!=0 or
                type(row.get('generation')) is not int or row['generation']<1):
                raise ValueError('elevation witness channel, ordering, or phase is invalid')
            if row['channel']!=0: continue
            ordinal+=1
            row_retired=row.get('retired')
            expected_ordinal=(type(row_retired) is int and row_retired>last_retired and
                              (partial_allowed or row_retired==ordinal))
            terminal_retired=item.get('retired')
            if not (mask&1) or type(row.get('selected_mask')) is not int or row['selected_mask']!=mask or \
               type(row.get('phase')) is not int or row['phase'] not in (0,2) or \
               type(row_retired) is not int or not expected_ordinal or \
               (type(terminal_retired) is int and row_retired>terminal_retired):
                raise ValueError('invalid retirement witness')
            last_retired=row_retired
            source=row.get('source'); pc=row.get('pc'); blob=row.get('bytes'); opcode=row.get('opcode')
            if type(source) is not dict or type(source.get('version')) is not int or source.get('version')!=version or source.get('dialect')!=dialect:
                raise ValueError('witness source profile mismatch')
            if type(source.get('kind')) is not int or type(source.get('id')) is not int: raise ValueError('invalid witness source identity')
            if source['kind']!=3 or source['id']!=1:
                if receipt['schema'] in ELEVATION_SCHEMAS:
                    raise ValueError('elevation retirement is not bound to the root script')
                foreign=True; continue
            if source.get('code_sha256')!=digest or source.get('resource_sha256')!=digest or \
               type(source.get('body_offset')) is not int or source['body_offset']!=0 or \
               type(source.get('body_size')) is not int or source['body_size']!=len(code) or \
               type(source.get('resource_kind')) is not int or source['resource_kind']!=0 or \
               type(source.get('resource_id')) is not int or source['resource_id']!=0:
                raise ValueError('root source identity mismatch')
            if receipt['schema']=='fdisbull-object-inventory-native-1' and (
                row.get('slot')!=0 or row.get('slot_generation')!=0 or
                type(row.get('generation')) is not int or row['generation']<1):
                raise ValueError('owner/pickup retirement lacks the isolated root execution identity')
            if type(pc) is not int or not 0<=pc<len(code) or type(blob) is not str or not blob or len(blob)%2 or \
               any(c not in '0123456789abcdef' for c in blob): raise ValueError('invalid witness instruction')
            raw=bytes.fromhex(blob)
            if code[pc:pc+len(raw)]!=raw or type(opcode) is not int or opcode!=raw[0]:
                raise ValueError('witness instruction bytes mismatch')
            decoded=row.get('decoded')
            if type(decoded) is not dict or type(decoded.get('size')) is not int or decoded['size']!=len(raw) or \
               type(decoded.get('next')) is not int or decoded['next']!=pc+len(raw) or \
               type(decoded.get('handler_id')) is not int or type(decoded.get('handler')) is not str:
                raise ValueError('witness decode extent mismatch')
            if receipt['schema']=='fdisbull-dialog-narrator-native-1':
                transfer=row.get('transfer')
                if (row.get('slot')!=0 or row.get('slot_generation')!=0 or
                    type(row.get('generation')) is not int or row['generation']<1 or
                    type(row.get('next_pc')) is not int or row['next_pc']!=decoded['next'] or
                    decoded.get('branch')!=-1 or decoded.get('conditional')!=0 or
                    row.get('branch_taken') is not False or type(transfer) is not dict or
                    transfer.get('has_active') is not True or transfer.get('active_kind')!=3 or
                    transfer.get('active_id')!=1 or transfer.get('active_hash')!=digest or
                    transfer.get('active_slot')!=0 or transfer.get('active_generation')!=0 or
                    transfer.get('active_pc')!=decoded['next']):
                    raise ValueError('narrator retirement lacks the isolated root frontier identity')
            if receipt['schema'] in ELEVATION_SCHEMAS:
                branch=decoded.get('branch'); conditional=decoded.get('conditional')
                taken=row.get('branch_taken'); transfer=row.get('transfer')
                if (type(row.get('slot')) is not int or row['slot']!=0 or
                    type(row.get('slot_generation')) is not int or row['slot_generation']!=0 or
                    type(row.get('generation')) is not int or row['generation']<1 or
                    row['generation']!=elevation_checkpoint['control_generation'] or
                    row.get('phase')!=0 or type(branch) is not int or
                    type(conditional) is not int or conditional not in (0,1) or
                    type(taken) is not bool):
                    raise ValueError('elevation retirement lacks root execution identity')
                if branch==-1:
                    frontier=decoded['next']
                    if conditional!=0 or taken:
                        raise ValueError('elevation fallthrough has inconsistent branch fields')
                elif branch<0:
                    raise ValueError('elevation branch target is negative')
                else:
                    if conditional==0 and not taken:
                        raise ValueError('elevation unconditional jump was not taken')
                    frontier=branch if taken else decoded['next']
                if (type(row.get('next_pc')) is not int or row['next_pc']!=frontier or
                    type(transfer) is not dict or transfer.get('has_active') is not True or
                    type(transfer.get('active_kind')) is not int or transfer.get('active_kind')!=3 or
                    type(transfer.get('active_id')) is not int or transfer.get('active_id')!=1 or
                    transfer.get('active_hash')!=digest or
                    type(transfer.get('active_slot')) is not int or transfer.get('active_slot')!=0 or
                    type(transfer.get('active_generation')) is not int or transfer.get('active_generation')!=0 or
                    type(transfer.get('active_pc')) is not int or transfer.get('active_pc')!=frontier or
                    transfer.get('active_has_slot') is not False or
                    type(transfer.get('active_slot_status')) is not int or transfer.get('active_slot_status')!=0 or
                    type(transfer.get('active_cpu_status')) is not int or
                    transfer.get('active_cpu_status')!=(3 if opcode==0 else 1) or
                    type(transfer.get('active_runnable')) is not bool or
                    transfer.get('active_runnable') is not (opcode!=0) or
                    transfer.get('has_caller') is not False):
                    raise ValueError('elevation retirement lacks bound root transfer frontier')
            if receipt['schema']=='fdisbull-generic-native-witness-1':
                transfer=row.get('transfer')
                branch=decoded.get('branch');conditional=decoded.get('conditional');taken=row.get('branch_taken')
                if (type(branch) is not int or type(conditional) is not int or conditional not in (0,1) or
                    type(taken) is not bool):
                    raise ValueError('generic retirement lacks branch frontier fields')
                if branch==-1:
                    frontier=decoded['next']
                    if conditional!=0 or taken:
                        raise ValueError('generic fallthrough contradicts branch fields')
                elif branch<0:
                    raise ValueError('generic branch target is negative')
                else:
                    if conditional==0 and not taken:
                        raise ValueError('unconditional jump was marked untaken')
                    frontier=branch if taken else decoded['next']
                if (row.get('slot')!=0 or row.get('slot_generation')!=0 or
                    type(row.get('next_pc')) is not int or row['next_pc']!=frontier or type(transfer) is not dict or
                    transfer.get('has_active') is not True or transfer.get('active_kind')!=3 or
                    transfer.get('active_id')!=source['id'] or transfer.get('active_hash')!=digest or
                    transfer.get('active_slot')!=0 or transfer.get('active_generation')!=0 or
                    transfer.get('active_pc')!=row['next_pc']):
                    raise ValueError('generic retirement lacks bound transfer identity')
            if receipt['schema']=='fdisbull-object-inventory-native-1':
                transfer=row.get('transfer')
                if (type(transfer) is not dict or transfer.get('has_active') is not True or
                    transfer.get('active_kind')!=3 or transfer.get('active_id')!=1 or
                    transfer.get('active_hash')!=digest or transfer.get('active_slot')!=0 or
                    transfer.get('active_generation')!=0 or transfer.get('active_pc')!=decoded['next']):
                    raise ValueError('owner/pickup transfer does not match its root instruction')
            if receipt['schema'] in TEXT_PRINT_SCHEMAS:
                transfer=row.get('transfer')
                if (row.get('slot')!=0 or row.get('slot_generation')!=0 or
                    type(row.get('generation')) is not int or row['generation']<1 or
                    type(transfer) is not dict or transfer.get('has_active') is not True or
                    transfer.get('active_kind')!=3 or transfer.get('active_id')!=1 or
                    transfer.get('active_hash')!=digest or transfer.get('active_slot')!=0 or
                    transfer.get('active_generation')!=0 or transfer.get('active_pc')!=decoded['next']):
                    raise ValueError('PRINT witness lacks the isolated root instruction identity')
            retired.append((opcode,decoded.get('handler_id'),decoded.get('handler'),pc))
        if receipt['schema']==ROOM_COLOR_SCHEMA:
            _room_color_validate_witnesses(item,expected_room,digest)
            _room_color_validate_scene(item,expected_room,digest,witnesses,room_color_snapshots)
        if receipt['schema'] in ROOM_LOAD_SCHEMAS:
            branch=receipt['schema']==ROOM_LOAD_BRANCH_SCHEMA
            _room_load_validate_witnesses(item,expected_room_load,digest,branch)
            _room_load_validate_scene(item,expected_room_load,digest,branch,
                room_load_branch_snapshots if branch else room_load_same_snapshots)
        if receipt['schema']=='fdisbull-object-inventory-native-1' and executed and mask&1:
            if len(retired)!=item['retired'] or not any(row[0]==item['opcode'] for row in retired):
                raise ValueError('owner/pickup success lacks its retired target opcode')
            if not any(row[0]==item['opcode'] and row[2] in ('o2_setOwnerOf','o2_pickupObject') for row in retired):
                raise ValueError('owner/pickup success lacks an owner/pickup handler witness')
            if retired and item['expected_terminal'][2] != next(
                row['transfer']['active_pc'] for row in reversed(witnesses)
                if row.get('channel')==0 and row.get('source',{}).get('kind')==3 and row.get('source',{}).get('id')==1):
                raise ValueError('owner/pickup terminal PC differs from the retired source frontier')
        if receipt['schema'] in TEXT_PRINT_SCHEMAS and mask&1:
            if len(retired)!=item['retired']:
                raise ValueError('PRINT retirement count differs from ordered witnesses')
            if executed:
                target={
                    (0,'direct'):(0x14,'o_print'),(0,'direct_2e'):(0x2e,'o_print'),
                    (0,'direct_ae'):(0xae,'o_print'),(0,'variable'):(0x94,'o5_print'),
                    (0,'ego'):(0x0d,'o_printEgo'),(0,'ego_75'):(0x75,'o_printEgo'),
                    (0,'ego_wide'):(0x0d,'o_printEgo'),
                    (1,'direct'):(0x14,'o5_print'),(2,'direct'):(0x14,'o5_print'),
                    (1,'variable'):(0x94,'o5_print'),(2,'variable'):(0x94,'o5_print'),
                    (1,'ego'):(0xd8,'o5_printEgo'),(2,'ego'):(0xd8,'o5_printEgo')}.get((version,name))
                if target is None:
                    # Other executed cases use the literal o_print/o5_print path;
                    # aliases are explicitly named above so their dispatch cannot
                    # be credited by inference from a shared handler.
                    target=(0x14,'o_print' if version==0 else 'o5_print')
                if not any(op==target[0] and handler==target[1] for op,_,handler,_ in retired):
                    raise ValueError('PRINT success lacks its exact retired dispatch byte')
                if (version,name,target[0]) in TEXT_PRINT_ALIAS_CASES:
                    text_alias_retired.add((version,name,target[0]))
        if receipt['schema']=='fdisbull-object-position-native-1':
            expected=position_program(version,name,item['axis'],bool(item['opcode']&0x80))
            if mask&1 and len(retired)!=len(expected['spans']):
                raise ValueError('object-position retirement count differs from authored frontier')
            if not mask&1 and retired:
                raise ValueError('object-position has channel-zero rows with observation disabled')
            if mask&1:
                for got,want in zip(retired,expected['spans']):
                    pc,size,opcode,handler_id,handler=want
                    if got!=(opcode,handler_id,handler,pc):
                        raise ValueError('object-position retired instruction differs from authored span')
                source_rows=[row for row in witnesses if row.get('channel')==0]
                for row,want in zip(source_rows,expected['spans']):
                    pc,size,opcode,handler_id,handler=want
                    decoded=row['decoded'];transfer=row.get('transfer')
                    if (row.get('slot')!=0 or row.get('slot_generation')!=0 or
                        type(row.get('generation')) is not int or row['generation']<1 or
                        row.get('pc')!=pc or row.get('next_pc')!=pc+size or
                        row.get('bytes')!=expected['code'][pc:pc+size].hex() or
                        decoded.get('branch')!=-1 or decoded.get('conditional')!=0 or
                        decoded.get('handler_id')!=handler_id or decoded.get('handler')!=handler or
                        type(transfer) is not dict or transfer.get('has_active') is not True or
                        transfer.get('active_kind')!=3 or transfer.get('active_id')!=1 or
                        transfer.get('active_hash')!=sha256(expected['code']).hexdigest() or
                        transfer.get('active_slot')!=0 or transfer.get('active_generation')!=0 or
                        transfer.get('active_pc')!=pc+size):
                        raise ValueError('object-position witness lacks exact root instruction identity')
                if executed:
                    qpc=expected['query_pc'];opcode=expected['opcode']
                    target=next((row for row in source_rows if row.get('pc')==qpc),None)
                    resolved=target.get('resolved_signed') if type(target) is dict else None
                    if (target is None or target.get('opcode')!=opcode or
                        target['decoded'].get('handler_id')!=expected['base_handler'][0] or
                        target['decoded'].get('handler')!=expected['base_handler'][1] or
                        target.get('branch_taken') is not False or target.get('destination')!=40 or
                        type(target.get('destination_after')) is not int or expected['result'] is None or
                        target.get('destination_after')!=expected['result']):
                        raise ValueError('object-position success lacks exact query result witness')
                    if (type(resolved) is not list or len(resolved)<2 or
                        any(type(value) is not int for value in resolved)):
                        raise ValueError('object-position query lacks signed operand witnesses')
                    if bool(opcode&0x80) and target.get('resolved_signed',[None,None])[1] != (
                        257 if name=='v0_wide_no_actor' else 65537 if name=='wide_positive' else
                        -1 if name=='negative_no_actor' else
                        1 if name=='actor' else 0 if name in ('zero_no_actor','v0_actor0') else 7):
                        raise ValueError('object-position variable operand witness differs from authored value')
        if receipt['schema'] in ELEVATION_SCHEMAS:
            expected=_elevation_program(receipt['schema'],
                name if receipt['schema']==ELEVATION_NATIVE_SCHEMA else None,
                None if receipt['schema']==ELEVATION_NATIVE_SCHEMA else item['value'])
            source_rows=[row for row in witnesses if row.get('channel')==0]
            want_rows=expected['spans'] if executed and mask&1 else []
            if len(source_rows)!=len(want_rows) or len(retired)!=len(want_rows):
                raise ValueError('elevation retirement count differs from authored source path')
            for index,(row,want) in enumerate(zip(source_rows,want_rows)):
                pc,size,opcode,handler_id,handler=want
                decoded=row['decoded']
                if receipt['schema']==ELEVATION_BRANCH_SCHEMA:
                    branch_spec={3:(16,1,item['value']==8),13:(20,0,True)}
                else:branch_spec={}
                expected_branch,expected_conditional,expected_taken=branch_spec.get(pc,(-1,0,False))
                frontier=expected['spans'][index+1][0] if index+1<len(expected['spans']) else expected['pc']
                if (row.get('pc')!=pc or row.get('bytes')!=expected['code'][pc:pc+size].hex() or
                    row.get('opcode')!=opcode or row.get('next_pc')!=frontier or
                    decoded.get('size')!=size or decoded.get('next')!=pc+size or
                    decoded.get('branch')!=expected_branch or
                    decoded.get('conditional')!=expected_conditional or
                    row.get('branch_taken') is not expected_taken or
                    decoded.get('handler_id')!=handler_id or decoded.get('handler')!=handler or
                    retired[index]!=(opcode,handler_id,handler,pc)):
                    raise ValueError('elevation retirement differs from authored instruction path')
                if receipt['schema']==ELEVATION_BRANCH_SCHEMA and pc==0:
                    writes=row.get('writes')
                    resolved=row.get('resolved_signed')
                    if (type(row.get('has_destination')) is not bool or row['has_destination'] is not True or
                        type(row.get('destination')) is not int or row['destination']!=40 or
                        type(row.get('destination_before')) is not int or row['destination_before']!=0 or
                        type(row.get('destination_after')) is not int or row['destination_after']!=item['value'] or
                        type(resolved) is not list or len(resolved)!=2 or
                        any(type(x) is not int for x in resolved) or resolved!=[0,1] or
                        type(writes) is not list or len(writes)!=1 or
                        type(writes[0]) is not dict or
                        any(type(writes[0].get(k)) is not int for k in ('index','before','after')) or
                        writes[0]!={'index':40,'before':0,'after':item['value']}):
                        raise ValueError('elevation getter result differs from authored actor value')
                if receipt['schema']==ELEVATION_BRANCH_SCHEMA and pc==3 and (
                    type(row.get('resolved_signed')) is not list or
                    len(row['resolved_signed'])!=2 or
                    any(type(x) is not int for x in row['resolved_signed']) or
                    row['resolved_signed']!=[item['value'],7]):
                    raise ValueError('elevation branch operands differ from authored comparison')
            if not (mask&1) and source_rows:
                raise ValueError('elevation DISASM witnesses exist while capture is disabled')
            scene=item.get('scene')
            if type(scene) is dict:
                observed_scene=scene.get('observed')
                observation=(observed_scene.get('observation') if type(observed_scene) is dict else None)
                channels=[sum(r.get('channel')==index for r in witnesses) for index in (0,1)]
                eligible=observation.get('eligible') if type(observation) is dict else None
                stored=observation.get('stored') if type(observation) is dict else None
                dropped=observation.get('dropped') if type(observation) is dict else None
                if (type(observation) is not dict or type(observation.get('mask')) is not int or
                    observation.get('mask')!=mask or type(eligible) is not list or len(eligible)!=2 or
                    any(type(x) is not int or x<0 for x in eligible) or
                    type(stored) is not list or len(stored)!=2 or
                    any(type(x) is not int or x<0 for x in stored) or
                    type(dropped) is not list or len(dropped)!=2 or
                    any(type(x) is not int or x<0 for x in dropped) or
                    any(eligible[i]!=stored[i]+dropped[i] for i in (0,1)) or
                    stored!=channels or dropped!=[0,0] or observation.get('exhausted') is not False or
                    observation.get('stored')!=[sum(r.get('channel')==0 for r in witnesses),
                                               sum(r.get('channel')==1 for r in witnesses)] or
                    observed_scene.get('witnesses')!=witnesses):
                    raise ValueError('elevation composed scene does not preserve loss-free observations')
                checkpoint=scene.get('checkpoint')
                if (type(checkpoint) is not dict or type(checkpoint.get('status')) is not int or
                    checkpoint.get('status')!=item.get('status') or
                    ('fault' in checkpoint and (type(checkpoint.get('fault')) is not int or
                                                checkpoint.get('fault')!=item.get('fault'))) or
                    type(checkpoint.get('retired')) is not int or
                    checkpoint.get('retired')!=item.get('retired') or
                    type(checkpoint.get('pc')) is not int or checkpoint.get('pc')!=expected['pc']):
                    raise ValueError('elevation scene checkpoint differs from receipt terminal')
            elif executed:
                raise ValueError('successful elevation case lacks bound scene snapshot')
        if receipt['schema']=='fdisbull-dialog-narrator-native-1' and name=='long_loss':
            if (len(retired)!=2 or [x[0] for x in retired]!=[0x1a,0x1a] or
                [x[3] for x in retired]!=[0,4] or [x[2] for x in retired]!=['o5_move','o5_move']):
                raise ValueError('long_loss diagnostics are not the exact witnessed prefix')
        if not executed: diagnostic+=1;continue
        state_tested+=1
        if foreign: foreign_count+=1;unsupported+=1;continue
        if receipt['schema']=='fdisbull-scumm-moving-native-1': unsupported+=1;continue
        complete_retirements=(len(retired)==item['retired'] and
                              (not retired or last_retired==item['retired']))
        if mask&1 and not complete_retirements:
            narrator_long_loss=(receipt['schema']=='fdisbull-dialog-narrator-native-1' and
                                name=='long_loss' and item.get('history_complete') is False)
            if partial_allowed or narrator_long_loss:
                unsupported+=1
            else:
                raise ValueError('incomplete retirement witnesses')
        if receipt['schema'] in ('fdisbull-ui-follow-native-1','fdisbull-ui-follow-v0-native-1') and mask&1:
            yield_opcode=0x10 if receipt['schema']=='fdisbull-ui-follow-v0-native-1' else 0x80
            if not retired or retired[-1][0]!=yield_opcode or retired[-1][3]!=len(code)-2 or code[-2:]!=bytes((yield_opcode,0)):
                raise ValueError('paused success lacks terminal retired yield')
        # A result without channel-0 retirement records (for masks 0 and 2)
        # remains a semantic test receipt, but cannot credit a bytecode row.
        if mask&1 and complete_retirements:
            for opcode,handler_id,handler,_pc in retired:
                observed.append((version,opcode,dialect,mask,receipt['schema']+':'+name,handler_id,handler))
    if receipt['schema'] in TEXT_PRINT_SCHEMAS:
        case_matrix=TEXT_PRINT_CASES_BY_SCHEMA[receipt['schema']]
        expected_contexts={(version,name,mask) for version,cases in case_matrix.items()
                           for name in cases for mask in MASKS}
        if text_contexts!=expected_contexts:
            raise ValueError('PRINT receipt context matrix is incomplete')
        if not TEXT_PRINT_ALIAS_CASES.issubset(text_alias_retired):
            raise ValueError('PRINT receipt lacks witnessed version-specific aliases')
    if receipt['schema']=='fdisbull-object-position-native-1':
        expected_contexts={(version,name,axis,variable,mask)
            for version,case_map in POSITION_CASES.items() for name,variables in case_map.items()
            for axis in ('x','y') for variable in variables for mask in MASKS}
        if position_contexts!=expected_contexts:
            raise ValueError('object-position authored context matrix is incomplete')
    if receipt['schema']=='fdisbull-dialog-narrator-native-1':
        if narrator_contexts!=NARRATOR_CONTEXTS:
            raise ValueError('narrator context matrix is incomplete')
    if receipt['schema']==ELEVATION_NATIVE_SCHEMA:
        expected_contexts={(version,name,mask) for version in (1,2)
                           for name in ELEVATION_CASES for mask in MASKS}
        if elevation_contexts!=expected_contexts:
            raise ValueError('elevation native context matrix is incomplete')
    if receipt['schema']==ELEVATION_BRANCH_SCHEMA:
        expected_contexts={(version,value,mask) for version in (1,2)
                           for value in (7,8) for mask in MASKS}
        if elevation_branch_contexts!=expected_contexts:
            raise ValueError('elevation branch context matrix is incomplete')
    if receipt['schema']==ROOM_COLOR_SCHEMA:
        expected_contexts={(version,name,opcode,mask)
            for version,programs in ROOM_COLOR_PROGRAMS_BY_VERSION.items()
            for name,opcode in programs for mask in MASKS}
        if room_color_contexts!=expected_contexts:
            raise ValueError('room-color authored context matrix is incomplete')
    if receipt['schema']==ROOM_LOAD_SAME_SCHEMA:
        expected_contexts={(version,name,mask) for version in (1,2)
                           for name in ROOM_LOAD_SAME_CASES for mask in MASKS}
        if room_load_same_contexts!=expected_contexts:
            raise ValueError('same-room LOADROOM context matrix is incomplete')
    if receipt['schema']==ROOM_LOAD_BRANCH_SCHEMA:
        expected_contexts={(version,value,mask) for version in (1,2) for value in (0,1) for mask in MASKS}
        if room_load_branch_contexts!=expected_contexts:
            raise ValueError('branch LOADROOM context matrix is incomplete')
    return observed,state_tested,diagnostic,unsupported,foreign_count,admission_count


def optional_native_witness(receipt, item, binary_hash, required_binary_sha256, seen_cases):
    """Validate optional event3 rows embedded in legacy semantic receipts.

    The legacy receipt remains authoritative for its original assertions. This
    path adds byte-level credit only when a complete, successful retirement
    stream is retained for the exact source view and executable.
    """
    if 'witnesses' not in item:
        return ([],0,0,0,0,0)
    if required_binary_sha256 is None or binary_hash!=required_binary_sha256:
        raise ValueError('optional retirement evidence requires the exact executable binary')
    required=('witness_code_hex','outcome','status','fault','retired','witnesses')
    if any(key not in item for key in required):
        raise ValueError('partial native witness payload')
    code_hex=item['witness_code_hex']
    if type(code_hex) is not str or not code_hex or len(code_hex)%2 or any(c not in '0123456789abcdef' for c in code_hex):
        raise ValueError('invalid witness source bytes')
    code=bytes.fromhex(code_hex)
    if item.get('code_sha256')!=sha256(code).hexdigest():
        raise ValueError('witness source bytes differ from semantic receipt')
    expected_outcome='executed' if item['status']==3 else 'fault' if item['status']==5 else 'dependency' if item['status']==6 else None
    if expected_outcome is None or type(item['status']) is not int or type(item['fault']) is not int or \
       item['outcome']!=expected_outcome or type(item['retired']) is not int or item['retired']<0:
        raise ValueError('native witness terminal fields are inconsistent')
    asserted=item.get('asserted')
    if type(asserted) is dict and any(asserted[key]!=item[key] for key in ('status','fault','retired') if key in asserted):
        raise ValueError('native witness terminal differs from semantic assertions')
    if receipt.get('schema')=='fdisbull-scumm-full-service-test-receipt-1' and (
        (item['status'],item['fault'],item['retired'],item['outcome']) !=
        (3,0,item.get('prior_retired',-1)+2,'executed')):
        raise ValueError('service witness terminal differs from completed request')
    if receipt.get('schema')=='fdisbull-scumm-full-alias-receipt-1':
        expected_status=item.get('asserted',{}).get('status') if type(item.get('asserted')) is dict else None
        expected_retired=item.get('asserted',{}).get('retired') if type(item.get('asserted')) is dict else None
        if (item['status'],item['fault'],item['retired']) != (expected_status,0,expected_retired):
            raise ValueError('alias witness terminal differs from dispatch assertions')
    identity=item.get('case')
    if identity is None:
        # Alias receipts identify a dispatch by its byte and source-table kind.
        # Keep version/mask in the generated case key below, and retain opcode
        # and kind here so aliases with otherwise identical bytes stay distinct.
        identity='alias:'+str(item.get('kind'))+':'+str(item.get('opcode'))
    proof={'schema':'fdisbull-generic-native-witness-1','binary_sha256':binary_hash,
           'allow_partial_retirements':True,
           'cases':[{'case':receipt['schema']+':'+str(identity)+
                       (':capacity='+str(item['capacity']) if 'capacity' in item else ''),
                     'version':item['version'],'dialect':item['dialect'],
                     'mask':item['mask'],'code_hex':code_hex,'code_sha256':item['code_sha256'],
                     'outcome':item['outcome'],'status':item['status'],'fault':item['fault'],
                     'retired':item['retired'],'passed':item['passed'],'witnesses':item['witnesses']}]}
    return witness_cases(proof,binary_hash,seen_cases)


def build_ledger(audit_bytes, registry_bytes, receipts=(), *, binary_sha256=None, witness_only=False):
    if binary_sha256 is not None and not (type(binary_sha256) is str and len(binary_sha256)==64 and
            all(c in '0123456789abcdef' for c in binary_sha256)):
        raise ValueError('invalid required binary identity')
    audit=json.loads(audit_bytes); registry=json.loads(registry_bytes)
    if audit.get('schema')!='scumm-pinned-opcode-coverage-4' or audit.get('reference_commit')!=REFERENCE:
        raise ValueError('unsupported audit identity')
    if registry.get('schema')!='scumm-pinned-handler-registry-1' or registry.get('reference_commit')!=REFERENCE:
        raise ValueError('unsupported handler registry identity')
    handlers=registry.get('handlers'); rows=audit.get('rows')
    if not isinstance(handlers,list) or len(handlers)!=145 or not isinstance(rows,list) or len(rows)!=768:
        raise ValueError('unexpected audit/handler count')
    ids={h['handler_id']:h['handler'] for h in handlers}
    if len(ids)!=145 or len(set(ids.values()))!=145 or set(ids)!=set(range(1,146)):
        raise ValueError('handler registry IDs are not unique')
    known={(c.name,v):c for c in CASES for v in c.versions}
    if len(known)!=sum(len(c.versions) for c in CASES): raise ValueError('duplicate case identity')
    observed={}; observed_seen=set(); alias_observed=set(); alias_seen=set()
    service_observed=set(); service_seen=set(); range_observed=set(); range_seen=set()
    binaries=set(); unbound_receipts=0
    known_services={(c.name,v):c for c in RANDOM_CASES for v in c.versions}
    witness_observed=[]; witness_seen=set(); witness_state=witness_diagnostic=witness_unsupported=witness_foreign=witness_admissions=0; receipt_seen=set()
    def merge_witness_result(result):
        nonlocal witness_state,witness_diagnostic,witness_unsupported,witness_foreign,witness_admissions
        records,states,diagnostics,unsupported,foreign,admissions=result
        witness_observed.extend(records);witness_state+=states;witness_diagnostic+=diagnostics
        witness_unsupported+=unsupported;witness_foreign+=foreign;witness_admissions+=admissions
    for receipt in receipts:
        schema=receipt.get('schema')
        if witness_only and schema not in WITNESS_SCHEMAS:
            if schema not in LEGACY_SCHEMAS: raise ValueError('unsupported test receipt')
        if schema in WITNESS_SCHEMAS:
            receipt_digest=sha256(json.dumps(receipt,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            if receipt_digest in receipt_seen: raise ValueError('duplicate witness receipt')
            receipt_seen.add(receipt_digest)
            merge_witness_result(witness_cases(receipt,binary_sha256,witness_seen))
            binaries.add(binary_sha256)
            continue
        if schema not in LEGACY_SCHEMAS:
            raise ValueError('unsupported test receipt')
        binary_hash=receipt.get('binary_sha256')
        if binary_sha256 is not None and binary_hash!=binary_sha256:
            raise ValueError('receipt is not bound to the required binary')
        if binary_hash is None: unbound_receipts+=1
        elif type(binary_hash) is str and len(binary_hash)==64 and all(c in '0123456789abcdef' for c in binary_hash):
            binaries.add(binary_hash)
        else: raise ValueError('invalid receipt binary identity')
        if schema=='fdisbull-scumm-full-range-test-receipt-1':
            for item in receipt.get('cases',[]):
                case=next((c for c in RANGE_CASES if c.name==item.get('case')),None)
                version,mask=item.get('version'),item.get('mask')
                if case is None or type(version) is not int or version not in (1,2) or type(mask) is not int or mask not in MASKS or \
                   item.get('dialect')!='classic' or item.get('passed') is not True or item.get('reset_verified') is not True or \
                   item.get('code_sha256')!=sha256(case.code).hexdigest() or \
                   (item.get('status'),item.get('fault'),item.get('retired'))!=(case.status,case.fault,case.retired) or \
                   item.get('vars_sha256')!=sha256(json.dumps(list(case.expected_vars),separators=(',',':')).encode()).hexdigest() or \
                   item.get('writes_sha256')!=sha256(json.dumps(list(case.expected_writes),separators=(',',':')).encode()).hexdigest():
                    raise ValueError('range receipt lacks exact vector/history assertions')
                token=(case.name,version,mask)
                if token in range_seen: raise ValueError('duplicate range receipt')
                range_seen.add(token)
                if not witness_only: range_observed.add(token)
                merge_witness_result(optional_native_witness(receipt,item,binary_hash,binary_sha256,witness_seen))
            continue
        if schema=='fdisbull-scumm-full-service-test-receipt-1':
            for item in receipt.get('cases',[]):
                case=known_services.get((item.get('case'),item.get('version')))
                mask=item.get('mask'); capacity=item.get('capacity')
                if case is None or type(mask) is not int or mask not in MASKS or type(capacity) is not int or \
                   (mask,capacity) not in ((0,128),(1,128),(2,128),(3,128),(3,1)) or \
                   item.get('dialect')!='classic' or item.get('passed') is not True or \
                   item.get('code_sha256')!=sha256(case.code).hexdigest() or item.get('request_max')!=case.maximum or \
                   item.get('reply')!=case.reply or item.get('destination_value')!=case.expected_destination or \
                   item.get('prior_retired')!=case.prior_retired or item.get('protocol')!='request-reply-completion-reset':
                    raise ValueError('service receipt lacks exact protocol assertions')
                token=(case.name,item['version'],mask,capacity)
                if token in service_seen: raise ValueError('duplicate service receipt')
                service_seen.add(token)
                if not witness_only: service_observed.add(token)
                merge_witness_result(optional_native_witness(receipt,item,binary_hash,binary_sha256,witness_seen))
            continue
        if schema=='fdisbull-scumm-full-alias-receipt-1':
            if receipt.get('registry_sha256')!=sha256(registry_bytes).hexdigest():
                raise ValueError('alias receipt registry mismatch')
            for item in receipt.get('cases',[]):
                version,opcode,mask=item.get('version'),item.get('opcode'),item.get('mask')
                if type(version) is not int or version not in STOP or type(opcode) is not int or type(mask) is not int or mask not in MASKS:
                    raise ValueError('invalid alias identity')
                kind='stop' if opcode in STOP[version] else 'noop' if opcode in DUMMY[version]+CLASSIC_SWITCH[version] else None
                code=bytes([opcode,0x46,20,0]) if 0<=opcode<=255 else b''
                expected={'status':3,'pc':1 if kind=='stop' else 4,'retired':1 if kind=='stop' else 3,
                          'var20':0 if kind=='stop' else 1,
                          'disasm':([opcode] if kind=='stop' else [opcode,0x46,0]) if mask&1 else []}
                if kind is None or item.get('kind')!=kind or item.get('dialect')!='classic' or item.get('passed') is not True or \
                   item.get('reset_verified') is not True or item.get('code_sha256')!=sha256(code).hexdigest() or item.get('asserted')!=expected:
                    raise ValueError('alias receipt lacks exact semantic assertions')
                token=(version,opcode,mask)
                if token in alias_seen: raise ValueError('duplicate alias receipt')
                alias_seen.add(token)
                if not witness_only: alias_observed.add(token)
                merge_witness_result(optional_native_witness(receipt,item,binary_hash,binary_sha256,witness_seen))
            continue
        for item in receipt.get('cases',[]):
            key=(item.get('case'),item.get('version')); case=known.get(key)
            mask=item.get('mask'); dialect=item.get('dialect')
            if case is None or type(mask) is not int or mask not in MASKS or dialect not in DIALECTS:
                raise ValueError('unknown test case identity')
            if item.get('code_sha256')!=sha256(case.code).hexdigest() or item.get('passed') is not True:
                raise ValueError('receipt lacks matching passing authored case')
            expected={'status':case.status,'fault':case.fault,'pc':case.pc,'retired':case.retired,
                      'vars':{str(i):value for i,value in case.expected_vars}}
            if item.get('asserted')!=expected or item.get('restart_replay') is not True:
                raise ValueError('receipt does not contain the expected semantic assertions')
            token=(key[0],key[1],dialect,mask)
            if token in observed_seen: raise ValueError('duplicate case receipt')
            observed_seen.add(token)
            if not witness_only: observed[token]=item
            merge_witness_result(optional_native_witness(receipt,item,binary_hash,binary_sha256,witness_seen))
    result=[]; seen=set()
    for row in rows:
        version=int(row['version']); opcode=int(row['opcode']); key=(version,opcode)
        if key in seen or version not in (0,1,2) or not 0<=opcode<=255:
            raise ValueError('duplicate or invalid opcode row')
        seen.add(key); ident=int(row['handler_id']); handler=row['source_handler']
        if ids.get(ident)!=handler: raise ValueError('row/handler registry mismatch')
        planned=[c for c in CASES if version in c.versions and opcode in c.reached_opcodes]
        dialects={}
        for dialect in DIALECTS:
            alias_kind='stop' if opcode in STOP[version] else 'noop' if opcode in DUMMY[version]+CLASSIC_SWITCH[version] else None
            dialects[dialect]={}
            for mask in MASKS:
                planned_cases=[c.name for c in planned] if dialect=='classic' else []
                observed_cases=[c.name for c in planned if (c.name,version,dialect,mask) in observed]
                if dialect=='classic' and alias_kind:
                    label=f'alias:{alias_kind}:{opcode:02x}'; planned_cases.append(label)
                    if (version,opcode,mask) in alias_observed: observed_cases.append(label)
                if dialect=='classic':
                    for service in RANDOM_CASES:
                        if version in service.versions and service.code[service.request_pc]==opcode:
                            label='service:'+service.name; planned_cases.append(label)
                            if any((service.name,version,mask,capacity) in service_observed for capacity in (1,128)):
                                observed_cases.append(label)
                    for case in RANGE_CASES:
                        if version in (1,2) and case.code[0]==opcode:
                            label='range:'+case.name;planned_cases.append(label)
                            if case.retired and (case.name,version,mask) in range_observed:
                                observed_cases.append(label)
                for wversion,wopcode,wdialect,wmask,label,hid,hname in witness_observed:
                    if (wversion,wopcode,wdialect,wmask)==(version,opcode,dialect,mask):
                        if type(hid) is not int or ids.get(hid)!=hname or hid!=ident: raise ValueError('witness handler mismatch')
                        if label not in observed_cases: observed_cases.append(label)
                dialects[dialect][str(mask)]={'planned_cases':planned_cases,'observed_cases':observed_cases}
        result.append({'version':version,'opcode':opcode,'handler_id':ident,'handler':handler,
                       'source':f"{row['table_source']}:{row['table_line']}", 'dialects':dialects,
                       'scope':'dispatch entry; game validity and complete semantics not established'})
    if seen!={(v,b) for v in range(3) for b in range(256)}: raise ValueError('incomplete dispatch matrix')
    return {'schema':'fdisbull-scumm-full-runtime-coverage-1','reference_commit':REFERENCE,
            'audit_sha256':sha256(audit_bytes).hexdigest(),'registry_sha256':sha256(registry_bytes).hexdigest(),
            'rows':result, 'summary':{'dispatch_rows':len(result),'handlers':len(ids),
                'passing_case_contexts':len(observed),'passing_alias_contexts':len(alias_observed),
                'passing_service_contexts':len(service_observed),'passing_range_contexts':len(range_observed),
                'witness_retirements':len(witness_observed),'witness_state_tested_contexts':witness_state,
                'witness_diagnostic_contexts':witness_diagnostic,'witness_unsupported_contexts':witness_unsupported,
                'witness_foreign_source_contexts':witness_foreign,'witness_admission_rejections':witness_admissions,
                'binary_sha256s':sorted(binaries),
                'exact_binary_sha256':binary_sha256,
                'unbound_receipts':unbound_receipts,'unobserved_is_not_implemented':True},
            'qualification':(('Retirement-only ledger: opcode rows are credited only from validated actual retirement witnesses. '
                'Validated optional witnesses embedded in legacy semantic receipts are retained; legacy inferred case coverage is excluded.' if witness_only else
                'Observed cases are bounded assertions; flags, game validity and other operand values remain unproven.')
                if binary_sha256 is not None else
                ('Historical retirement-only aggregation; no exact binary is required.' if witness_only else
                 'Historical aggregation only: no exact binary is required. These observations do not qualify a current executable.'))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--audit',type=Path,required=True); p.add_argument('--registry',type=Path,required=True)
    p.add_argument('--receipt',type=Path,action='append',default=[]); p.add_argument('--output',type=Path,required=True)
    p.add_argument('--qemu',type=Path,required=True,help='exact executable whose receipts are being qualified')
    p.add_argument('--witness-only',action='store_true',help='credit only validated actual retirement witnesses; retain optional witnesses in legacy receipts')
    a=p.parse_args(); out=build_ledger(a.audit.read_bytes(),a.registry.read_bytes(),[json.loads(x.read_text()) for x in a.receipt],
                                     binary_sha256=sha256(a.qemu.read_bytes()).hexdigest(),witness_only=a.witness_only)
    with a.output.open('x',encoding='utf-8') as stream: json.dump(out,stream,indent=2,sort_keys=True); stream.write('\n')

if __name__=='__main__': main()
