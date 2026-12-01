"""Source-derived signed/byte range fixtures, including atomic invalid tail."""
from dataclasses import dataclass

@dataclass(frozen=True)
class RangeCase:
    name: str
    code: bytes
    variable_count: int
    cutscene_exit_key: int
    expected_vars: tuple[int,...]
    status: int
    fault: int
    retired: int
    expected_writes: tuple[tuple[int,int,int],...]

VALUES=tuple(i-127 for i in range(255))
WORDS=b''.join((value&65535).to_bytes(2,'little') for value in VALUES)
NORMALIZED=tuple(27 if i==131 and value==4 else value for i,value in enumerate(VALUES))
BYTE_RESULT=(0,27,128,255)
RANGE_CASES=(
    RangeCase('word_max',bytes.fromhex('a600ff')+WORDS+b'\x00',256,131,NORMALIZED+(0,),3,0,2,
              tuple((i,0,value) for i,value in enumerate(NORMALIZED))),
    RangeCase('byte_hook',bytes.fromhex('262804000480ff00'),128,41,
              (0,)*40+BYTE_RESULT+(0,)*84,3,0,2,
              tuple((40+i,0,value) for i,value in enumerate(BYTE_RESULT))),
    # Safe full-profile policy rejects an out-of-range tail before any write.
    RangeCase('invalid_tail',bytes.fromhex('26fe0301020300'),256,-1,(0,)*256,5,5,0,()),
)
