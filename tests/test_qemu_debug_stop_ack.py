"""Exercise the producer's actual eligibility and pause predicates without a guest."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

import pytest


NATIVE = Path(__file__).resolve().parents[1] / "native"


def checked_patch(directory, name):
    package = NATIVE / directory
    manifest = json.loads((package / name).read_bytes())
    assert manifest["default"] is False
    for part in ("requires", "patch"):
        if part not in manifest:
            continue
        row = manifest[part]
        raw = (package / row["path"]).read_bytes()
        assert sha256(raw).hexdigest() == row["sha256"] and len(raw) == row["bytes"]
    return manifest, raw.decode()


def test_debug_stop_is_an_isolated_producer_delta():
    manifest, patch = checked_patch("qemu-debug-stop-ack", "source-manifest.json")
    assert manifest["version"] == "10.0.13"
    file, = manifest["files"]
    assert file["path"] == "system/cpus.c"
    assert file["before"]["sha256"] == "9209e7f70aa7a57ecf27f887a5d03aee332d58434ddd924cb879cda8882ae20e"
    assert patch.count("--- a/") == patch.count("+++ b/") == 1
    assert patch.startswith("--- a/system/cpus.c\n+++ b/system/cpus.c\n")
    added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
    assert "pause_vcpus(debug_stop_needs_ack(state));" in added
    assert "while (!all_vcpus_paused(wait_for_debug_ack))" in added
    assert "pause_vcpus(false);" in added
    assert not any(term in added for term in ("->stop =", "->stopped =", "sleep(", "getenv(", "fdb_pause_trace"))


def test_echo_extension_changes_only_direct_read_eligibility():
    manifest, patch = checked_patch("dosbox-console-wait", "echo-manifest.json")
    file, = manifest["files"]
    assert file["path"] == "src/dos/dos.cpp"
    old, = [line[1:] for line in patch.splitlines() if line.startswith("- ")]
    new, = [line[1:] for line in patch.splitlines() if line.startswith("+ ")]
    assert old != new and new.replace("reg_ah != 0x01 && ", "") == old
    assert "reg_ah != 0x07 && reg_ah != 0x08" in old


def test_compiled_debug_stop_predicates(tmp_path):
    cc = shutil.which("cc")
    if cc is None:
        pytest.skip("C compiler required for the isolated producer predicates")
    _, patch = checked_patch("qemu-debug-stop-ack", "source-manifest.json")
    # Read the two C functions directly from the postimage side of the diff.
    # No scheduling behavior is simulated by the host checks below.
    text = "\n".join(line[1:] for line in patch.splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))

    def function(name):
        first = text.index("static bool " + name + "(")
        return text[first:text.index("\n}", first) + 2]

    src = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
typedef struct CPUState {
    bool created, unplug, stopped, stop, self;
    struct CPUState *next;
} CPUState;
typedef int RunState;
enum { RUN_STATE_DEBUG = 1, REPLAY_MODE_NONE = 0, ICOUNT_PRECISE = 1 };
static CPUState *first_cpu;
static int replay_mode, clock_mode;
static bool multi, tcg;
#define CPU_NEXT(cpu) ((cpu)->next)
#define CPU_FOREACH(cpu) for ((cpu)=first_cpu; (cpu); (cpu)=(cpu)->next)
#define qemu_cpu_is_self(cpu) ((cpu)->self)
#define qemu_tcg_mttcg_enabled() multi
#define tcg_enabled() tcg
#define icount_enabled() clock_mode
""" + function("debug_stop_needs_ack") + "\n" + function("all_vcpus_paused") + r"""
int main(void) {
    CPUState cpu = { .created = true, .stopped = true, .stop = true };
    CPUState other = cpu;
    /* Sweep each guard independently, including the disabled TCG build. */
    for (int omit = 0; omit <= 10; omit++) {
        first_cpu = omit == 1 ? NULL : &cpu;
        cpu.next = omit == 2 ? &other : NULL;
        cpu.created = omit != 3;
        cpu.stopped = omit != 4;
        cpu.unplug = omit == 5;
        cpu.self = omit == 6;
        clock_mode = omit == 7 ? 0 : ICOUNT_PRECISE;
        tcg = omit != 8;
        multi = omit == 9;
        replay_mode = omit == 10;
        assert(!debug_stop_needs_ack(0));
#ifdef CONFIG_TCG
        assert(debug_stop_needs_ack(RUN_STATE_DEBUG) == (omit == 0));
#else
        assert(!debug_stop_needs_ack(RUN_STATE_DEBUG));
#endif
    }
    assert(all_vcpus_paused(false));
    assert(!all_vcpus_paused(true));
    cpu.stop = false;
    assert(all_vcpus_paused(true));
    cpu.stopped = false;
    assert(!all_vcpus_paused(true) && !all_vcpus_paused(false));
    cpu.stopped = cpu.stop = cpu.unplug = true;
    assert(all_vcpus_paused(true));
    cpu.unplug = cpu.created = false;
    assert(all_vcpus_paused(true));
    return 0;
}
"""
    for mode in ([], ["-DCONFIG_TCG"]):
        binary = tmp_path / ("with-tcg" if mode else "without-tcg")
        subprocess.run([cc, "-std=c11", *mode, "-x", "c", "-", "-o", str(binary)],
                       input=src, text=True, check=True, timeout=30)
        subprocess.run([str(binary)], check=True, timeout=10)
