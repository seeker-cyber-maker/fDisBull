# Installed 0.35 Tic-Tac-Toe comparison

December 12, 2026. The [verification record](verification.json) pins source commit `689b29f0`, the installed development wheel, the original freeware COM, QEMU, DOSBox-X, the FreeDOS boot image and four JUnit runs. The test was copied from that exact source commit into an isolated harness. Every loaded fDisBull module came from the isolated wheel.

Two native tests passed for a physical first move and a fresh full round. The complete round compared seven board and text observations across QEMU and DOSBox-X, then reset and exited with code zero on both. A QEMU-only cold replay passed. A paired cold round compared ten board and text observations across the two engines, used two process runs per backend and exited zero on both. The stricter guest-instruction checkpoint test passed once for each backend. Six selected tests passed with no skips.

The comparison uses the declared physical keyboard route and backend-specific guest clock advances. Screenshots remain backend-specific. The result does not establish pixel, audio or clock equivalence. It also does not resolve the earlier DOSBox-X callback-stop failure at another cut or the separate corrupt MCB shutdown case. Real games with additional media and protected mode, the published kit and the wider campaign remain unqualified. DOSBox-X remains the default.

