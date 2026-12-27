# Optional QEMU source-video retirement

This is the two-file delta used for the December 1 video candidate on the
instrumented QEMU 10.0.13 source tree. It adds the stopped-only QMP command
`x-fdisbull-invalidate-video-frame`. The native owner keeps its fresh token,
generation and clock epoch. Old pixels and any unfinished raster are retired.
An owned VM restore can then start a fresh stream. A source checkpoint has
a distinct contract and may still retain the original image.

The [manifest](source-manifest.json) records the original individual patch
hashes, exact file preimages, postimages and combined patch. Only the headers
of the two original diffs changed. Both postimages matched the local candidate
sources byte for byte after independent replay. This delta requires the
matching fDisBull extensions in the manifest. It is insufficient on stock
QEMU or an arbitrary earlier stage of the patch series.

Use a private copy of the matching source tree. In its root, with `DELTA`
set to the absolute path of this directory, verify the base digests and run

```sh
shasum -a 256 system/fdisbull-video-frame.c qapi/fdisbull-video-frame.json
git apply --check "$DELTA/qemu-video-invalidate.patch"
git apply "$DELTA/qemu-video-invalidate.patch"
shasum -a 256 system/fdisbull-video-frame.c qapi/fdisbull-video-frame.json
```

Check both postimages before building. A new build must establish its own
runtime identity. Select it explicitly for the native DOS and clock tests.
Keep existing saves with their original producer. No pin change is implied.

For the [public observer and restart check](../../docs/QEMU_SPECTATOR.md),
require both `FDISBULL_REQUIRE_QEMU_SPECTATOR=1` and
`FDISBULL_REQUIRE_QEMU_ACTIVE_VIDEO_RESTORE=1`. Also run
`tests/test_qemu_video_frame_native.py` and
`tests/test_qemu_owned_checkpoint_native.py` with the same producer.
