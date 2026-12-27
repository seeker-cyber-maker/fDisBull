# Local 0.35 package fallback rehearsal

December 12, 2026. The source head was `689b29f0`. [Verification data](verification.json) records the exact artifact and native input SHA-256 values, JUnit results, module-origin hashes and observed test receipts. The binary inputs and generated states remain private.

The same authored COM test ran twice from different distributions of the local 0.35 candidate. One run imported fDisBull from a wheel installed into an isolated virtual environment. The other imported it from the extracted tool ZIP. An explicit pytest plugin checked that every loaded fDisBull module came from the selected distribution. Both runs passed with no skips.

Each run captured a DOSBox-X native state and a QEMU DOS process checkpoint, then verified cross-format load refusals. An armed input was cancelled before dispatch and required explicit resolution. A separate QEMU input command was sent once with its acknowledgement deliberately discarded. The quarantined QEMU owner retained a `delivery_unknown` receipt, closed without launching a fallback, and left the debug-run count unchanged. A new, explicitly selected DOSBox-X session refused the QEMU checkpoint and completed the authored program with exit code 37.

The comparison uses one authored program on macOS arm64. It establishes package routing for these requests in this development build. The official published 0.35 kit, real games, Windows shared-core behavior, cold restore and the full fallback campaign remain unqualified. DOSBox-X remains the default.

