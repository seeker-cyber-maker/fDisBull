"""Independent authored random-input scenarios; no random sequence is asserted."""
from dataclasses import dataclass

@dataclass(frozen=True)
class RandomCase:
    name: str
    versions: tuple[int,...]
    code: bytes
    request_pc: int
    request_next_pc: int
    prior_retired: int
    destination: int
    maximum: int
    reply: int
    expected_destination: int
    cutscene_exit_key: int=-1

# Pinned script_v5.cpp:1428-1432: int maximum, random(uint), setResult.
# Pinned Common::RandomSource::getRandomNumber(uint): inclusive maximum,
# including UINT32_MAX handling. Sequence/distribution is not assumed here.
RANDOM_CASES=(
    RandomCase('random_immediate_0',(0,1,2),bytes.fromhex('16280000'),0,3,0,40,0,0,0),
    RandomCase('random_immediate_9',(0,1,2),bytes.fromhex('16280900'),0,3,0,40,9,9,9),
    RandomCase('random_cutscene_write',(0,1,2),bytes.fromhex('16280900'),0,3,0,40,9,4,27,40),
    RandomCase('random_variable_300',(1,2),bytes.fromhex('1a142c0196281400'),4,7,1,40,300,300,300),
    RandomCase('random_uint32_max_zero',(1,2),bytes.fromhex('1a14ffff96281400'),4,7,1,40,0xffffffff,0,0),
    RandomCase('random_uint32_max_high',(1,2),bytes.fromhex('1a14ffff96281400'),4,7,1,40,0xffffffff,0xffffffff,-1),
)
