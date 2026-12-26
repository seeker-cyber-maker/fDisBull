"""A protected caller is still observable after restoring its guest."""

import pytest

from test_z_rust_near_live import capture, check, clock, elapsed, ok, opened, snapshot


@pytest.mark.parametrize("profile", ["fixed", "ordinary"])
def test_restored_callsite_can_finish_without_running_past_the_hit(tmp_path, profile):
    with opened(tmp_path, "tally", profile) as (z, base):
        site = base + 176
        d = z.ctx.d
        assert d.step(1, timeout_ms=30000)["steps"] == 1
        check(z, "tally", base, 176, 3, 0, 0)
        saved = ok(z, "session-save", slot="caller")
        assert d.step(5, timeout_ms=30000)["steps"] == 5
        check(z, "tally", base, 181, 3, 3, 3)
        restored = ok(z, "session-restore", slot="caller")
        assert saved["sha256"] == restored["sha256"]
        assert clock(z)["stop"]["reason"] == "load"
        check(z, "tally", base, 176, 3, 0, 0)
        watch = "native-capture-watch"
        start = clock(z)
        armed = ok(z, watch, op="arm", name="after_load", callsites=[site, base + 182],
                   code_selector=8, argument_registers=["eax", "edi"], guest_ms=200, timeout_ms=45000)
        assert armed["candidate_hit"] and armed["hit_callsite"] == site
        assert ok(z, watch)["candidate_hit"]
        before = clock(z)
        assert (before["icount"], before["ns"]) == (start["icount"], start["ns"])
        with elapsed(z, profile, 5):
            result = ok(z, watch, op="finish")
        assert result["watch"]["phase"] == "finished"
        capture(result["capture"], profile, site, base + 208, 3, 5)
        check(z, "tally", base, 181, 3, 3, 3)
        assert not d._native_control_ids()
        before = snapshot(z, base)
        duplicate = z.handle(dict(verb=watch, params=dict(op="arm", name="after_load",
                                                          callsites=[site], code_selector=8)))
        assert not duplicate["ok"] and "already" in duplicate["error"]["message"]
        assert snapshot(z, base) == before
        replay = ok(z, "invoke-captured-call", name="after_load", args={"eax": 4},
                    guest_ms=200, timeout_ms=45000)
        assert int(replay["returned_eax"], 16) == 7
        check(z, "tally", base, 181, 3, 7, 4)


@pytest.mark.parametrize("profile", ["fixed", "ordinary"])
@pytest.mark.parametrize("operation", ["invoke", "replay"])
@pytest.mark.parametrize("response", ["refused", "lost"])
def test_confirmed_refusal_and_lost_acceptance_have_different_recovery(
        tmp_path, monkeypatch, profile, operation, response):
    from copy import deepcopy
    from test_z_rust_near_live import PROGRAMS

    with opened(tmp_path, "tally", profile) as (z, base):
        d = z.ctx.d
        listing = ok(z, "list")["builtin_parameters"]
        for verb in ("invoke-native", "invoke-captured-call"):
            assert listing[verb]["refusal_receipt"] == dict(
                feature="near_refusal_v1", available=d._native_feature("near_refusal_v1"), automatic_retry=False)
        original = ok(z, "session-save", slot="entry")
        if operation == "invoke":
            key = "native_call_pending"
            request = dict(verb="invoke-native", params=dict(entry=base + 208, boundary=base + 96,
                           code_selector=8, expected_hex=PROGRAMS["tally"][208:224].hex(), args={"eax": 7}))
        else:
            key = "native_contract_pending"
            ok(z, "capture-native-call", name="earlier", callsite=base + 176, code_selector=8,
               argument_registers=["eax", "edi"], guest_ms=200, timeout_ms=45000)
            request = dict(verb="invoke-captured-call", params=dict(name="earlier", args={"eax": 4},
                                                                   guest_ms=200, timeout_ms=45000))
        before = snapshot(z, base)
        send = d.probe.native_control
        attempts = []

        def transport(action, payload, **options):
            if action != "near_frame" or payload["action"]["op"] != operation:
                return send(action, payload, **options)
            attempts.append(operation)
            if response == "refused":
                # A stale ticket or signature must fail at the server.
                # Only the request changes. No guest bytes are edited.
                payload = deepcopy(payload)
                if operation == "invoke":
                    payload["action"]["signature"][0] ^= 1
                else:
                    payload["action"]["mark"] = 0
                return send(action, payload, **options)
            reply = send(action, payload, **options)
            assert reply.get("ticket" if operation == "replay" else "op")
            raise TimeoutError("lost the accepted reply")

        with monkeypatch.context() as patch:
            patch.setattr(d.probe, "native_control", transport)
            failed = z.handle(request)
        assert not failed["ok"] and attempts == [operation]
        if response == "refused" and d._native_feature("near_refusal_v1"):
            assert failed["error"]["type"] == "RustDOSNearRefusal", failed["error"]
            assert snapshot(z, base) == before
            ok(z, "session-save", slot="unchanged")
            result = ok(z, request["verb"], **request["params"])
            assert int(result["returned_eax"], 16) == 7
            if operation == "invoke":
                check(z, "tally", base, 96, 3, 7, 7)
            else:
                check(z, "tally", base, 181, 3, 7, 4)
        else:
            # Older servers do not supply evidence of a read-only refusal.
            expected = "TimeoutError" if response == "lost" else "RustDOSEditConflict"
            assert failed["error"]["type"] == expected, failed["error"]
            assert z.ctx.state[key]["phase"] == "requesting"
            refused = z.handle(dict(verb="session-save", params=dict(slot="blocked")))
            assert not refused["ok"] and "interrupted caller" in refused["error"]["message"]
            assert "blocked" not in z.ctx._session_slots
            restored = ok(z, "session-restore", slot="entry")
            assert restored["sha256"] == original["sha256"] and key not in z.ctx.state
            check(z, "tally", base, 96, 3, 0, 0)
            ok(z, "session-save", slot="recovered")
