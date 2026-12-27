"""Drive the actual local debugger calls using Unicorn for the COM instructions.

This is a host control integration test. The transports and the DOS parent
are authored peers. Separate native tests require both full emulators.
"""
import struct

import pytest

from fdisbull.qemu_dos_process import observe_mcbs
from test_qemu_dos_async_resume import owned
from test_qemu_dos_control_rpc_native import PROGRAM, _exercise


@pytest.mark.parametrize('owned', [PROGRAM], indirect=True, ids=['real16'])
def test_control_sequence_with_real_instruction_effects(owned, monkeypatch):
    uc = pytest.importorskip('unicorn')
    from unicorn import x86_const as x86
    s, p = owned.session, owned.peer
    s._process['entry'] = dict(cs=p.cs, ip=p.ip)
    s.project.analyze(max_instructions=32)
    base = p.cs * 16
    struct.pack_into('<BHH', p.ram, 0x10000, ord('M'), 0x1800, 0xffe)
    struct.pack_into('<BHH', p.ram, base-16, ord('Z'), p.cs, 0x1000)
    p.ram[base:base+2] = b'\xcd\x20'
    struct.pack_into('<H',p.ram,base+0x16,0x1800)
    p.ram[base+0x100:base+0x100+len(PROGRAM)] = PROGRAM
    s._process['allocation'] = observe_mcbs(lambda a,n: bytes(p.ram[a:a+n]),0x1000)[-1]
    cpu = uc.Uc(uc.UC_ARCH_X86, uc.UC_MODE_16)
    cpu.mem_map(0, 0x100000)
    cpu.mem_write(0, bytes(p.ram))
    for segment in (x86.UC_X86_REG_CS, x86.UC_X86_REG_SS, x86.UC_X86_REG_DS, x86.UC_X86_REG_ES):
        cpu.reg_write(segment, p.cs)
    cpu.reg_write(x86.UC_X86_REG_EAX, 0xFACE0000)
    cpu.reg_write(x86.UC_X86_REG_ESP, p.sp)
    cpu.reg_write(x86.UC_X86_REG_IP, p.ip)
    cpu.reg_write(x86.UC_X86_REG_EFLAGS, 0x202)
    original_registers, original_call = p.registers, p.call
    path, exits = [], []

    def registers():
        values = original_registers()
        for name in ('eax','ebx','ecx','edx','esi','edi','ebp','esp','eflags','ds','es','fs','gs'):
            values[name] = hex(cpu.reg_read(getattr(x86,'UC_X86_REG_'+name.upper())))
        return values

    def call(command,*args,**kwargs):
        value = original_call(command,*args,**kwargs)
        if command != 'human-monitor-command':
            return value
        bank = registers()
        value = value.replace('EFL=00000202',f"EFL={int(bank['eflags'],16):08x}")
        for name in ('ds','es','fs','gs'):
            selector = int(bank[name],16)
            value += f'{name.upper()} ={selector:04x} {selector*16:08x} 0000ffff 00009300\n'
        return value

    def before(engine,address,size,_):
        if (1,address,1) in p.points:
            engine.emu_stop()
            return
        path.append(address-base)

    def interrupt(engine,number,_):
        ax = engine.reg_read(x86.UC_X86_REG_AX)
        assert number == 0x21 and ax >> 8 == 0x4c
        exits.append(ax & 0xff)
        engine.emu_stop()

    cpu.hook_add(uc.UC_HOOK_CODE,before)
    cpu.hook_add(uc.UC_HOOK_INTR,interrupt)

    def execute(command, timeout_ms=1000, **kwargs):
        assert command in ('s','c') and timeout_ms > 0
        cpu.emu_start(base+p.ip, base+0x142, count=1 if command=='s' else 16)
        p.ip, p.sp = cpu.reg_read(x86.UC_X86_REG_IP), cpu.reg_read(x86.UC_X86_REG_SP)
        p.ram[base:base+65536] = cpu.mem_read(base,65536)
        if exits:
            struct.pack_into('<BHH',p.ram,0x10000,ord('Z'),0,0x7000)
            owned.finish(code=exits[0])
        return b'T05thread:01;', False

    monkeypatch.setattr(p,'registers',registers)
    monkeypatch.setattr(p,'call',call)
    monkeypatch.setattr(p,'execute',execute)
    p.on_continue = lambda: execute('c')
    assert _exercise(s) == ('0x00000125','3f30',37)
    assert path == [0x100,0x103,0x106,0x120,0x122,0x125,0x109,0x10c]
    assert exits == [37] and not p.points and owned.serial.reads == 1
