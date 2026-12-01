"""Independent authored full-runtime cases, derived from pinned handlers.

The registry records intended assertions; no case counts as observed until a
native run succeeds for its exact version, dialect and observation mask.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class Case:
    name: str
    versions: tuple[int, ...]
    code: bytes
    expected_vars: tuple[tuple[int, int], ...]
    status: int
    fault: int
    pc: int
    retired: int
    reached_opcodes: tuple[int, ...]
    purpose: str
    cutscene_exit_key: int = -1
    yield_after: bool = False
    object_rows: tuple[tuple[int, int], ...] = ()
    object_final_rows: tuple[tuple[int, int], ...] = ()

CASES=(
    # Pinned script_v2.cpp:503-560,625-656; no intrinsic/dirty effects.
    Case('object_state_bits_and_branches', (1,2), bytes.fromhex(
         '2701002f010003002c28016701006f010003002c290157010037010017010077010000'),
         ((40,0),(41,0)),3,0,35,9,(0x27,0x2f,0x67,0x6f,0x57,0x37,0x17,0x77,0x00),
         'locked/touchable/pickupable changes and state-dependent branches',-1,False,
         ((0,0),(7,0),(3,8),(5,1))),
    Case('object_variable_operand', (1,2), bytes.fromhex('1a280100a72800'),
         ((40,1),),3,0,7,3,(0x1a,0xa7,0x00),'variable-form locked-state object ID',-1,False,
         ((0,0),(7,0),(3,8),(5,1)),((0,0),(7,4),(3,8),(5,1))),
    Case('object_table_missing', (1,2), bytes.fromhex('27010000'),
         ((40,0),),6,0,0,0,(),'missing object table blocks before mutation'),
    Case('object_id_out_of_range', (1,2), bytes.fromhex('27040000'),
         ((40,0),),5,13,0,0,(),'object index equal to table count faults before mutation',-1,False,
         ((0,0),(7,0),(3,8),(5,1))),
    Case('object_intrinsic_pending', (1,2), bytes.fromhex('07010000'),
         ((40,0),),6,0,0,0,(),'intrinsic state blocks until dirty-rectangle effects exist',-1,False,
         ((0,0),(7,0),(3,8),(5,1))),
    Case('yield_resume_v0', (0,), bytes.fromhex('461410461400'), ((20,2),),3,0,6,4,
         (0x46,0x10,0x00),'yield resumes without repeating earlier effects',-1,True),
    Case('yield_resume_v12', (1,2), bytes.fromhex('461480461400'), ((20,2),),3,0,6,4,
         (0x46,0x80,0x00),'yield resumes without repeating earlier effects',-1,True),
    # script_v0.cpp:358-364: the word helper fetches an unsigned byte.
    Case('v0_byte_word', (0,), bytes.fromhex('1a28ff5a280100'), ((40,256),),3,0,7,3,
         (0x1a,0x5a,0x00),'byte-width direct word and 32-bit addition'),
    # script_v5.cpp:getVarOrDirectWord calls fetchScriptWordSigned; v2 arithmetic uses int32 vars.
    Case('signed_scalar', (1,2), bytes.fromhex('1a28ffff5a2802003a2801004614c61400'),
         ((40,0),(20,0)),3,0,17,6,(0x1a,0x5a,0x3a,0x46,0xc6,0x00),
         'signed direct word, addition, subtraction, increment and decrement'),
    # script_v2.cpp:450-455 readVar redirects indices 14..16 through the stored value.
    Case('indirect_read', (1,2), bytes.fromhex('1a0e2a001a2a02019a290e00'),
         ((14,42),(42,258),(41,258)),3,0,12,4,(0x1a,0x9a,0x00),
         'indirect index 14 reads full value 258, not its low byte'),
    # script_v2.cpp:491-493 result position is read indirectly through an unredirected variable.
    Case('indirect_destination', (1,2), bytes.fromhex('1a0f2d000a0f050000'),
         ((15,45),(45,5)),3,0,9,3,(0x1a,0x0a,0x00),
         'indirect result destination writes through variable 15'),
    Case('wide_variable_operands', (1,2), bytes.fromhex(
         '1a28ff7f5a28ff7f5a2802001a29ffffda29289a2a29ba292800'),
         ((40,65536),(41,-1),(42,65535)),3,0,26,8,
         (0x1a,0x5a,0xda,0x9a,0xba,0x00),
         'variable-form arithmetic preserves full int32 operand'),
    Case('declared_signed32_wrap', (1,2), bytes.fromhex('1a28ff7f')+bytes.fromhex('da2828')*16+
         bytes.fromhex('5a28ff7f5a28ff7f5a28010046289a2928c62800'),
         ((40,2147483647),(41,-2147483648)),3,0,72,24,
         (0x1a,0xda,0x5a,0x46,0x9a,0xc6,0x00),
         'declared deterministic int32 wrap at both boundaries'),
    # script_v2.cpp:600-625 narrows the bit index to byte but tests full truth value.
    Case('bitvar_set_read_clear', (1,2), bytes.fromhex('1b10000f01312810000f1b10000f0000'),
         ((1,0),(40,1)),3,0,16,4,(0x1b,0x31,0x00),'set, read and clear bit 31'),
    Case('bitvar_wide_truth', (1,2), bytes.fromhex('1a1400015b0000001400'),
         ((0,1),(20,256)),3,0,10,3,(0x1a,0x5b,0x00),'truth operand 256 remains true'),
    Case('bitvar_byte_index', (1,2), bytes.fromhex('1a1400019b0000140100'),
         ((0,1),(16,0),(20,256)),3,0,10,3,(0x1a,0x9b,0x00),'bit index 256 narrows to zero'),
    Case('invalid_indirect_read', (1,2), bytes.fromhex('1a0effff9a290e00'),
         ((14,-1),(41,0)),5,5,4,1,(0x1a,),
         'invalid negative redirected index faults before destination mutation'),
    Case('out_of_range_indirect_read', (1,2), bytes.fromhex('1a0e80009a290e00'),
         ((14,128),(41,0)),5,5,4,1,(0x1a,),
         'redirected index equal to declared variable count faults atomically'),
    Case('truncated_word', (1,2), bytes.fromhex('1a28ff'), ((40,0),),5,2,0,0,(),
         'truncated instruction faults without retirement or destination mutation'),
    Case('sentence_selector_252', (1,2), bytes.fromhex('1a14fc009914'),
         ((20,252),),6,0,4,1,(0x1a,),
         'short selector frame at EOF remains valid; semantic handler blocks'),
    Case('sentence_selector_508', (1,2), bytes.fromhex('1a14fc019914'),
         ((20,508),),5,2,4,1,(0x1a,),
         'selector 508 is not byte-narrowed to 252 and long frame faults truncated'),
    Case('sentence_selector_65532', (1,2), bytes.fromhex('1a14ff7f5a14fd7f9914'),
         ((20,65532),),5,2,8,2,(0x1a,0x5a),
         'selector 65532 is not byte-narrowed to 252 and long frame faults truncated'),
    Case('sentence_selector_indirect_508', (1,2), bytes.fromhex('1a0e2a001a2afc01990e'),
         ((14,42),(42,508)),5,2,8,2,(0x1a,),
         'selector via indirect variable 14 retains full 508 before framing'),
    # script_v2.cpp:1367-1389 narrows both ordered operands to uint16.
    Case('ordered_unsigned16', (1,2), bytes.fromhex('1a28ffff7828000003002c290100'),
         ((40,-1),(41,0)),3,0,14,3,(0x1a,0x78,0x00),
         'ordered comparison narrows -1 to 65535 before comparing with zero'),
    # script_v5.cpp:1519-1529 uses int16 locals in equality tests.
    Case('equal_truncates_int16', (1,2), bytes.fromhex('1a28ff7f5a28ff7f5a2802004828000003002c290100'),
         ((40,65536),(41,1)),3,0,22,6,(0x1a,0x5a,0x48,0x2c,0x00),
         'equality compares 65536 as int16 zero'),
    Case('equal_negative_and_65535', (1,2), bytes.fromhex('1a28ffff1a29ff7f5a29ff7f5a290100c8282903002c2a0100'),
         ((40,-1),(41,65535),(42,1)),3,0,25,7,(0x1a,0x5a,0xc8,0x2c,0x00),
         'int16 equality compares -1 and resolved variable value 65535'),
    # writeVar remaps the configured cutscene key; direct arithmetic bypasses it.
    Case('cutscene_key_write_paths', (1,2), bytes.fromhex(
         '1a2803005a2801009a29281a2804009a2a281a28030046289a2b2800'),
         ((40,27),(41,4),(42,27),(43,27)),3,0,28,9,
         (0x1a,0x5a,0x9a,0x46,0x00),'writeVar hook versus direct arithmetic',40),
)
