"""Exercise the guest event clock with synthetic timestamps on the build host."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_event_wait_uses_one_sample_and_clamps_before_narrowing(tmp_path):
    cc = shutil.which('cc')
    if cc is None:
        pytest.skip('C compiler required for the Wine event timer contract')
    agent = (Path(__file__).resolve().parents[1] / 'src/fdisbull/wine_guest/agent.c').read_text()
    start = agent.index('static DWORD event_wait_ms(')
    helper = agent[start:agent.index('\n}', start) + 2]
    assert 'WaitForDebugEvent(&ev,event_wait_ms(deadline,10))' in agent
    assert 'DWORD remaining=event_wait_ms(deadline,n);' in agent
    harness = r'''
#include <stdint.h>
#include <assert.h>
typedef uint64_t ULONGLONG;
typedef uint32_t DWORD;
static ULONGLONG tick;
static ULONGLONG GetTickCount64(void) { return tick++; }
''' + helper + r'''

int main(void) {
    tick = 40;
    assert(event_wait_ms(41, 600000) == 1 && tick == 41);
    assert(event_wait_ms(41, 600000) == 0 && tick == 42);
    assert(event_wait_ms(41, 10) == 0 && tick == 43);
    assert(event_wait_ms(100, 10) == 10 && tick == 44);
    assert(event_wait_ms(100, 100) == 56 && tick == 45);
    assert(event_wait_ms(UINT64_MAX, 10) == 10 && tick == 46);
    tick = UINT32_MAX;
    assert(event_wait_ms((ULONGLONG)UINT32_MAX + 9, 10) == 9);
    return 0;
}
'''
    source, binary = tmp_path / 'wait.c', tmp_path / 'wait'
    source.write_text(harness)
    subprocess.run([cc, '-std=c99', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(binary)],
                   check=True)
    subprocess.run([str(binary)], check=True, timeout=5)
