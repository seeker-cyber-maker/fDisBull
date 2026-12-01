# Same-room LOADROOM qualification

The v1/v2 Classic SMALL_HEADER caller compares the full signed resolved room operand with the live actor room. When equal, it skips the room transition and sets the RoomOwned full-redraw state. Unequal rooms remain a nonretiring transition dependency. The target diagnostic records the resolved operand; it does not assert a resource load or transition. This checkpoint establishes logical state and event behavior, not rendering or a complete room transition.

The guarded native run used binary SHA-256 `5f4dc43ffe8d7dbe0a26c96812884f6a5dfe1f3653c384dd33968c5b6b4d0223`. The same-room fixture recorded 152 contexts (64 executed, 80 dependencies, 8 faults); its receipt SHA-256 is `631b27ddfbc6036d5ab48b12723a4d8881918b14a165e2528e8251742d1c7cfb`. The conditional scene recorded 16 contexts (8 executed, 8 dependencies), receipt SHA-256 `5b213f2f89cf2cfd2a8509a9665bfe558d7679b7d18e2774ff3461ee18dc0549`. The inherited suites also passed in the same finite run. Its log SHA-256 is `44f4d06f344f88f3ad64e8bd0e514489ea990e843280648ee1b758b27e9caa89`; the guard reported exit 0 and no events.

The frozen overlay manifest SHA-256 is `19956c6c21f019e36d7f1fcbfca75d3fe60d212f46184da615346b758c338036`, and the immutable host closure manifest SHA-256 is `9252fac43f9f3e7c0e391dc8ba0cf2162367b654966e2e5caff49c68ef9787c2`.
