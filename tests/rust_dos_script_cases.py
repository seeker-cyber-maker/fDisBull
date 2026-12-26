"""The same authored DOS script can run in each available emulator profile."""
from test_rust_dos_actions import debug_profile


PROFILES = ("dosbox", "stock-real", "stock-v86", "native-real", "native-v86")


def script_profile(profile):
    assert profile in PROFILES
    if profile == "dosbox":
        return debug_profile("dosbox")
    exe, options = debug_profile("fork" if profile.startswith("native-") else "stock")
    options["real_mode"] = profile.endswith("-real")
    return exe, options


def launch(project, game, profile, **kwargs):
    exe, options = script_profile(profile)
    return project.debugger(exe, game, **options, **kwargs)


def script(d, *steps):
    report = d.script({"format": "fdisbull-script-1", "steps": list(steps)}, timeout_ms=60000)
    assert report["ok"], report.get("error")
    assert report["run"] == d.run_id and report["completed_steps"] == len(steps)
    assert [s["op"] for s in report["steps"]] == [s["op"] for s in steps]
    assert all(s["ok"] for s in report["steps"])
    return [s["result"] for s in report["steps"]]
