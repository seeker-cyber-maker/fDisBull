# Local 0.35 authored protected and V86 package run

December 12, 2026. The [verification record](verification.json) pins the source commit `2fa57196`, isolated installed wheel, QEMU image, FreeDOS boot image, DOSBox-X layers build, specialized large-page candidate and all selected test sources. The native inputs and checkpoint files remain local.

The installed wheel passed 18 authored real-mode, V86, protected-mode, remapped-task, LE trace/checkpoint and memory-rule cases with no skips. A separate paired source-code and PAE set passed 12 cases with no skips, including low-memory PAE 4 KiB and 2 MiB remaps, cold restore and the selected DOSBox-X large-page reference. Import checks confirmed that all fDisBull modules loaded from the isolated wheel.

The LE native tests formerly relied on the default image selector to expose the DOS MZ carrier. The loader now selects the embedded LE image by default. Three test imports were changed to request `image='mz'` explicitly. That is the established public selector for the carrier view. No loader or backend admission rule changed.

The first paired attempt used the console DOSBox-X build and failed because it lacked guarded instruction-fetch layers. The passing run used the pinned layers build and a separate large-page candidate. An older protected-code run with another QEMU image failed PAE image admission. The passing run here uses the pinned video/PAE QEMU candidate and does not expand the general high-RAM allowlist.

These authored fixtures do not load QEMM or EMM386. Vendor driver behavior, protected real games, Windows, high-RAM/PSE-36, release installation and full parity remain unqualified. DOSBox-X remains the default.

