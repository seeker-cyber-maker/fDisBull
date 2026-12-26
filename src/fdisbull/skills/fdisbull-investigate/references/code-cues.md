# Code cues: what a pattern usually means

Match what you see on the left, then do the check. A cue is a good first guess,
not proof. Most examples are 32-bit x86, with 16-bit DOS notes near the end.

## Contents

- [Print code you can read](#print-code-you-can-read)
- [Fields, arrays and tables](#fields-arrays-and-tables)
- [Decisions and loops](#decisions-and-loops)
- [Values](#values)
- [16-bit DOS](#16-bit-dos)
- [Find who uses a field](#find-who-uses-a-field)
- [Practice](#practice)

## Print code you can read

`disasm` returns full records. Keep only three columns, up to 500 lines at a time:

```sh
fdisbull disasm game.fdb --address 0x1000 --lines 40 | python3 -c '
import json, sys
for i in json.load(sys.stdin)["result"]["instructions"]:
    print(i["address"], i["mnemonic"], i["operands"])'
```

Numbers above 9 print in hex, so 12 is `0Ch` and field 16 is `[esi+10h]`.
Read in this order: the calls, then the compares and jumps, then the arithmetic.

## Fields, arrays and tables

| You see | Usually | Check |
| --- | --- | --- |
| `[reg+4]`, `[reg+8]` off one register | Fields of one record | Different sizes (byte, word, dword) off the same register make it a record, not an array |
| `[reg+2E4B38h]`, a constant as big as a data address | A global table, with the register as the offset into it | Is the constant inside the program's data range? |
| `[reg+reg*4]` | Array of 4-byte values | What limits the index? |
| `imul reg,12` or shifts and adds, then add a base | Array of records. 12 is the record size | Look for fields below 12 off the result |
| A pointer that grows by a fixed amount in a loop | A walk over an array. The amount is the record size | Same check |
| `[reg*8+BASE+4]` | Field 4 of an 8-byte record, or a table that starts at BASE+4 | Find another access with a different constant |
| `[ebp+8]`, `[ebp+0Ch]` | First and second argument | Only when the routine starts with `push ebp` / `mov ebp,esp` |
| `[ebp-4]` | Local variable | Same |

If arguments are not on the stack, look at which registers the routine reads
before it writes them.

## Decisions and loops

| You see | Usually | Check |
| --- | --- | --- |
| Compare, jump forward, both paths meet again | `if` | The code skipped by the jump runs when the jump's condition is **false** |
| Same, but the first path ends with a jump over the second | `if / else` | Both end at one place |
| A jump **backward** | A loop | What changes each time round? |
| First instruction jumps to a test at the bottom | `while` or `for` | The body can run zero times |
| Test at the bottom, with no test before the loop | `do while` | The body runs at least once |
| `cmp reg,5` / `ja` then `jmp [reg*4+TABLE]` | `switch` with 6 cases | The table is data. Read 6 addresses |
| Compare with 0 then set 0, compare with 100 then set 100 | Limit a value to 0..100 | Which limit is applied first? |
| `jl jg jle jge` | Signed numbers: money, coordinates, differences | Can it go below zero? |
| `jb ja jbe jae` | Unsigned: sizes, counts, addresses | Also used to test a range in one compare |

An optimiser often moves a `while` test to the bottom and puts one extra test
before the loop. Look for that extra test before calling it `do while`.

## Values

| You see | Usually | Check |
| --- | --- | --- |
| `test byte [reg+8],4` | One on/off flag, bit 2 of a flags byte | Who sets it (`or ...,4`) and clears it (`and ...,0FBh`)? |
| Compared with 0 and then used inside `[ ]` | Pointer | A flag or count is never used as an address |
| `movsx` / `movzx` | A small value being widened, signed / unsigned | Gives the field's true size and sign |
| Multiply, then divide by 100 | Percentage | Division drops the fraction. Note the order |
| Shift right by 8 or 16 after a multiply | Fixed-point fraction | 256 or 65536 stands for 1.0 |
| Value multiplied by a large odd constant, stored back, then shifted and masked | Random numbers | Each caller is a place where luck enters |
| `xor reg,reg` | Set to 0 | Not encryption. Look for two different operands |
| `rep movs` / `rep stos` | Copy / fill a block | The count times the width gives the size |

## 16-bit DOS

| You see | Usually | Check |
| --- | --- | --- |
| `les bx,[...]` then `[es:bx+8]` | Field 8 through a far pointer | The pointer is 4 bytes: offset, then segment |
| `[bp+4]` as the first argument | Near routine | It ends with `ret` |
| `[bp+6]` as the first argument | Far routine | It ends with `retf` |
| `add` then `adc`, or `sub` then `sbb` | One 32-bit value in two halves, often money | Read both halves together |

Two different segment and offset pairs can name the same byte. Compare
`segment * 16 + offset` in real mode only.

## Find who uses a field

`memory-accesses` works on a fixed address. It cannot find field 4 of a record
whose address is in a register, so an empty result there means little.

1. Run `fdisbull analyze PROJECT`. If `budget_exhausted` is true, run it again:
   code that was not decoded cannot be searched.
2. Print code as above, 500 lines at a time, and keep lines with `+4]`.
   Field 12 is `+0Ch]`.
3. Keep only the places where the register holds your kind of record. Look
   upward for the table base or record size.
4. Sort them: writes first, then compares, then other reads.

If you find nothing, write "none found in ADDRESS to ADDRESS", not "never used".

## Practice

This makes a 43-byte program written for this lab. Run it in an empty folder.

```sh
python3 -c 'open("p.bin","wb").write(bytes.fromhex("5589e55631d231c9eb176bf10c037508f6460804740a0fbf46043b450c7c01424183f90a7ce489d05e5dc3"))'
fdisbull import p.bin p.fdb --arch x86 --bits 32 --base 0x1000 --entry 0x1000
fdisbull analyze p.fdb
```

Print 21 lines from `0x1000`. You should see `push ebp` first and `ret` last, at
`0x102a`. Answer these before reading on:

1. How big is one record, and how many are there?
2. What are the two arguments?
3. Which fields are used, and what size is each?
4. What does the routine return?

**Answers.** (1) `imul esi,ecx,0Ch` gives 12 bytes, and `cmp ecx,0Ah` gives 10 records.
(2) `[ebp+8]` is the table address and `[ebp+0Ch]` is a limit. (3) Field 8 is a flags
byte and bit 2 is tested. Field 4 is a signed word. (4) The number of records
with that flag set and field 4 at or above the limit.

If you said "above the limit", look again: `jl` skips only the smaller values.
