# Owner and pickup qualification

The bounded v1/v2 Classic old-bundle owner and pickup path uses the native object context, current room, scheduler scope, and hidden inventory UI authorities. It preserves source order and reports unavailable cleanup or active rendering as dependencies. It does not qualify active inventory rendering, floating-object cleanup, object-script stopping, or all object operations.

The local candidate `qemu-system-scumm-owner-candidate5` has SHA-256 `ab44bdaa8e2d825d667859e0b85ec877203259f5d79599f10697a032a30a5ff4`. Its 216-context native receipt is SHA-256 `1e493926aa832dcd72d0dd609aaf6469de85f15689448f51bd64d99c7dca63d5`: 120 executions (72 changed and 48 no-ops), 72 faults, and 24 dependencies. Prior native regressions passed on the same binary; the preserved combined log SHA-256 is `98eb9e038d6475832440bd4207185cc3f7faf327228f907c8e01a289857770bf`. Both guarded runs completed with exit 0 and no events.

The private qualification manifest SHA-256 is `242212c7b7cc69a07d030e27eca79d3117c4d868a64d4d71003ba8bcda925770`; it records the candidate overlay, immutable host closure, receipt, and one unlinked `text_logic.c` difference. Earlier candidate4 and its scheduler-scope failure remain diagnostic evidence. No PRINT path is included in this checkpoint.
