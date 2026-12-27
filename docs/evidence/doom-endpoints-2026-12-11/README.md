# Paired Doom endpoints on December 11

These local runs used hash-checked private inputs. Both engines reached the
requested source counters. The revised DOSBox-X audio route uses a stopped
increment at each intervening game tick, with a fresh source match at either
end of each interval. It checks every breakpoint identity and the actual
stopped instruction. The display may require more than one observation after
the quit key. No second key is sent to elicit the prompt.

The [optional wave build](../../../native/dosbox-console-wait/README.md)
exposes complete mixer blocks in the live file. The earlier buffered run
failed its correlation gate and remains failed. See the measurements below
for the distinct scope of each attempt. The two clock readings include
debugger stops and cannot support a timing parity claim.

```json
{
  "date": "2026-12-11",
  "scope": "Local macOS arm64, private original Doom inputs, E1M1 only. Independent audio matches and normal guest exits. No PCM, onset, speed or native parity qualification.",
  "clock": {
    "start_tic": 120,
    "end_tic": 184,
    "summary": {
      "classification": "inconclusive",
      "dosbox": {
        "duration_ms": 1812.0,
        "nominal_delta_ms_per_tic": -0.25892857142857295,
        "per_tic_ms": 28.3125,
        "within_nominal_band": true
      },
      "interpretation_limit": "Elapsed time on each engine's own clock between source stops. The measurement includes debugger stops and cannot identify the cause of a timing difference.",
      "nominal_ms_per_tic": 28.571428571428573,
      "qemu": {
        "duration_ms": 1758.895232,
        "nominal_delta_ms_per_tic": -1.0886905714285717,
        "per_tic_ms": 27.482738,
        "within_nominal_band": false
      },
      "reason": "engine_local_clocks_with_debugger_stops",
      "span_ticks": 64,
      "stopped_clock_drift": {
        "advanced_ms": 0,
        "clock_advances_while_stopped": false,
        "probe_ms": 250
      },
      "tolerance_ms_per_tic": 1.0
    },
    "runtime_sha256": {
      "dosbox": "8d9e4d99446b3bfdad5c204af56f2d09c3d0a04be75da4112deb13b6cf73cf0e",
      "qemu": "54434b72d53908d81bd6d1c115e62f175ef14216b664ee7809bd96ddf73f30df"
    }
  },
  "prior_installed_reference_run": {
    "dosbox_runtime": "df2080bcd2e65aa8a8511ca0692d45d9b9f5355d673a83967c4abdab9672c47e",
    "control_stops": 20,
    "second_window_stops": 30,
    "control_correlation": 0.18056454237116326,
    "event_correlation": 0.9731442296684163,
    "exit_code": 0,
    "owner_reaped": true,
    "finalized": true,
    "prompt_samples": [
      {
        "changed": 2964,
        "tic": 116
      }
    ]
  },
  "standalone": {
    "dosbox_runtime": "0756fbeaf13fa6954a8dc239ba709f1ffe65f002252c44b59aafe79d2b6ba896",
    "control_stops": 20,
    "second_window_stops": 30,
    "control_correlation": 0.18572755243174197,
    "event_correlation": 0.977261405236664,
    "exit_code": 0,
    "owner_reaped": true,
    "finalized": true,
    "prompt_samples": [
      {
        "changed": 2963,
        "tic": 117
      }
    ]
  },
  "first_paired_audio_build": {
    "dosbox_runtime": "0756fbeaf13fa6954a8dc239ba709f1ffe65f002252c44b59aafe79d2b6ba896",
    "control_stops": 20,
    "second_window_stops": 30,
    "control_correlation": 0.1810344482718816,
    "event_correlation": 0.9765622902015767,
    "exit_code": 0,
    "owner_reaped": true,
    "finalized": true,
    "prompt_samples": [
      {
        "changed": 2999,
        "tic": 115
      }
    ]
  },
  "paired": {
    "dosbox": {
      "dosbox_runtime": "0756fbeaf13fa6954a8dc239ba709f1ffe65f002252c44b59aafe79d2b6ba896",
      "control_stops": 20,
      "second_window_stops": 30,
      "control_correlation": 0.18489857234645493,
      "event_correlation": 0.9750878412634221,
      "exit_code": 0,
      "owner_reaped": true,
      "finalized": true,
      "prompt_samples": [
        {
          "changed": 2964,
          "tic": 116
        }
      ]
    },
    "qemu": {
      "exit_code": 0,
      "owner_returncodes": [
        0
      ],
      "capture": {
        "dropped_frames": 0,
        "frames": 29213,
        "unit": "captured_pcm_frames"
      },
      "event_correlation": 0.9290459436155551
    }
  },
  "source_test_commit": "8b1ee7b8",
  "before": {
    "timed_pause": "Overshot the requested game tick 114 at 115.",
    "buffered_reference": "The original 16384-frame WAV buffer underreported the live extent. The strict score was 0.1351. In a diagnostic view of the finalized file, the strongest matching interval ended 7877 frames after that live boundary. That case failed.",
    "early_experimental_runs": "Separate attempts saw a missing mapped breakpoint within 2 seconds, delayed prompt drawing and an unchanged HUD. These observations do not establish a single native cause."
  },
  "method": "Verify both source endpoints, consecutive one-shot breakpoint IDs and the increment instruction between endpoints. Check two distinct windows with the unchanged 0.55 threshold and no post-window samples. Confirm finalized audio after guest termination.",
  "limits": "The candidate writes live mixer blocks in agent mode. The additional debugger stops and capture I/O may perturb both clocks. The cause and incidence of the historical timeout remain open."
}
```
