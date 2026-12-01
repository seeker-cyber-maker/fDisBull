#!/usr/bin/env python3
"""Bounded single-root v2 TCG scheduling acceptance; authored resources only."""

import argparse
import json
import tempfile
import subprocess
from pathlib import Path
from test_native import QMP, expect, architecture, WAIT, RETURN, BUDGET, FAULT, BLOCKED
from test_runtime_native import fixture


def root(qmp):
    return json.loads(qmp.get("scumm-root-json"))


def run(binary, code, mask, check_case):
    with tempfile.TemporaryDirectory(prefix="root-bank-") as directory:
        manifest = fixture(Path(directory), code)
        with QMP(
            binary, 2, code, 10, resource_manifest=manifest, root_slot=True
        ) as qmp:
            qmp.set("scumm-observation-mask", mask)
            check_case(qmp)


def yielding(qmp):
    initial = qmp.state()
    expect((initial["pc"], initial["retired"]), (0, 0), "initial")
    slot_state = root(qmp)
    expect(
        (
            slot_state["slot"],
            slot_state["script_id"],
            slot_state["cycle"],
            slot_state["status"],
        ),
        (1, 1, 0, 1),
        "root identity",
    )
    expect(qmp.run(), initial, "cont cannot start a pass")
    qmp.set("scumm-root-pass", True)
    yield_state = qmp.run()
    expect(
        (
            yield_state["pc"],
            yield_state["retired"],
            yield_state["status"],
            yield_state["vars"][20],
        ),
        (3, 2, WAIT, 1),
        "yield",
    )
    slot_state = root(qmp)
    expect(
        (
            slot_state["pc"],
            slot_state["retired"],
            slot_state["status"],
            slot_state["cycle"],
            slot_state["pass_active"],
        ),
        (3, 2, 1, 1, False),
        "yield slot",
    )
    expect(root(qmp), slot_state, "pure scheduler read")
    expect(qmp.state(), yield_state, "pure CPU read")
    expect(qmp.run(), yield_state, "no resume without pass")
    qmp.set("scumm-observation-clear", True)
    expect(root(qmp), slot_state, "clear preserves scheduler")
    expect(architecture(qmp.state()), architecture(yield_state), "clear preserves CPU")
    qmp.set("scumm-root-pass", True)
    return_state = qmp.run()
    expect(
        (
            return_state["pc"],
            return_state["retired"],
            return_state["status"],
            return_state["vars"][20],
        ),
        (6, 4, RETURN, 2),
        "one resume",
    )
    expect((root(qmp)["status"], root(qmp)["cycle"]), (3, 2), "terminal slot")
    qmp.command(
        "qom-set",
        {"path": qmp.cpu_path, "property": "scumm-root-pass", "value": True},
        error=True,
    )
    for reset in ("scumm-restart", "system_reset"):
        if reset == "system_reset":
            qmp.reset()
        else:
            qmp.set(reset, True)
        expect(
            (
                root(qmp)["cycle"],
                root(qmp)["pc"],
                root(qmp)["retired"],
                root(qmp)["status"],
            ),
            (0, 0, 0, 1),
            "reset root",
        )
        qmp.set("scumm-root-pass", True)
        expect(qmp.run()["status"], WAIT, "reset execution")


def budget(qmp):
    qmp.set("scumm-step-budget", 1)
    qmp.set("scumm-root-pass", True)
    budget_state = qmp.run()
    expect(
        (
            budget_state["status"],
            budget_state["pc"],
            root(qmp)["pass_active"],
            root(qmp)["cycle"],
        ),
        (BUDGET, 2, True, 1),
        "budget retains pass",
    )
    qmp.command(
        "qom-set",
        {"path": qmp.cpu_path, "property": "scumm-root-pass", "value": True},
        error=True,
    )
    yield_state = qmp.run()
    expect(
        (yield_state["status"], yield_state["pc"], root(qmp)["cycle"]),
        (WAIT, 3, 1),
        "budget resume same pass",
    )


def terminal(status, opcode):
    def check(qmp):
        qmp.set("scumm-root-pass", True)
        stopped_state = qmp.run()
        expect(
            (stopped_state["status"], stopped_state["pc"], stopped_state["retired"]),
            (status, 2, 1),
            "terminal boundary",
        )
        expect(stopped_state["fault_opcode"], opcode, "non-retiring opcode")
        if status == BLOCKED:
            scene = json.loads(qmp.get("scumm-scene-json"))
            expect(
                scene["checkpoint"]["blocked_reason"],
                "unimplemented_effect",
                "blocked effect",
            )
            qmp.set("scumm-decode-pc", stopped_state["pc"])
            qmp.set("scumm-decode-limit", 1)
            expect(qmp.decode()[0]["op"], "load_room", "decoded blocked instruction")
        expect(
            (root(qmp)["status"], root(qmp)["pass_active"], root(qmp)["pc"]),
            (3, False, 2),
            "terminal slot",
        )
        qmp.command(
            "qom-set",
            {"path": qmp.cpu_path, "property": "scumm-root-pass", "value": True},
            error=True,
        )

    return check


def external_stop(qmp):
    qmp.set("scumm-step-budget", 1000000000)
    qmp.set("scumm-root-pass", True)
    qmp.command("cont")
    qmp.command("stop")
    state = qmp.state()
    slot = root(qmp)
    expect(
        (slot["pc"], slot["retired"]),
        (state["pc"], state["retired"]),
        "external stop synchronization",
    )
    expect(
        (slot["pass_active"], slot["cycle"]), (True, 1), "external stop retains pass"
    )
    qmp.command("cont")
    qmp.command("stop")
    resumed = qmp.state()
    expect(
        (root(qmp)["pc"], root(qmp)["retired"]),
        (resumed["pc"], resumed["retired"]),
        "resumed synchronization",
    )
    expect(root(qmp)["cycle"], 1, "cont does not start a new pass")


def invalid_startup(binary):
    with tempfile.TemporaryDirectory(prefix="root-invalid-") as directory:
        code_path = Path(directory) / "code.bin"
        code_path.write_bytes(b"\x00")
        for machine in (
            "scumm-test,version=2,root-slot=on",
            "scumm-test,version=1,root-slot=on",
        ):
            process = subprocess.run(
                [
                    str(binary),
                    "-M",
                    machine,
                    "-kernel",
                    str(code_path),
                    "-accel",
                    "tcg,thread=single",
                    "-display",
                    "none",
                    "-nodefaults",
                ],
                capture_output=True,
                timeout=10,
                check=False,
            )
            expect(process.returncode != 0, True, "invalid startup rejected")
            expect(
                b"root-slot requires version=2 and resource-manifest" in process.stderr,
                True,
                "invalid startup diagnostic",
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    code = bytes.fromhex("461480461400")
    for mask in range(4):
        run(arguments.qemu, code, mask, yielding)
    invalid_startup(arguments.qemu)
    run(arguments.qemu, code, 3, budget)
    run(arguments.qemu, bytes.fromhex("461418fbff"), 0, external_stop)
    run(arguments.qemu, bytes.fromhex("461402"), 3, terminal(FAULT, 0x02))
    run(arguments.qemu, bytes.fromhex("4614720100"), 3, terminal(BLOCKED, 0x72))
    arguments.output.write_text(
        json.dumps(
            {
                "passed": True,
                "yield_masks": 4,
                "budget": True,
                "fault": True,
                "blocked": True,
                "reset_paths": 2,
            }
        )
        + "\n"
    )
    print("single root native checks passed")


if __name__ == "__main__":
    main()
