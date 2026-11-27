# Changelog

All notable changes to **StageSync** are documented in this file.

---

## [0.3.0] — 2026-11-27
### Added
* **Stream Mesh Edits Live (Toggleable):** Read-only `BMesh` streaming while an artist is inside Edit Mode (`Tab`), allowing teammates in Object Mode or Viewer-Only mode to watch vertex drags, extrusions, and bevels update in real time (~5 updates/sec).
* **Live-Stream Max Verts Safety Ceiling:** Configurable limit (default `50,000` verts) so dense high-poly sculpts stay responsive and fall back to syncing cleanly on Edit Mode exit.
* **Live `Viewer-Only` ↔ `Can Edit` Role Toggle:** Connected collaborators can switch between watching read-only and editing at any time without disconnecting (`set_role` protocol message). Switching to Viewer-Only automatically releases any held soft locks.
* **Edit-Mode Mesh Soft Locking:** Entering Edit Mode automatically soft-locks both the Object and its Mesh data-block so linked mesh instances can't be clobbered simultaneously.

### Verified
* Added live `set_role` unit tests (`tests/test_server_and_protocol.py`) and real Blender 5.3 Edit-Mode `BMesh` -> Object-Mode streaming assertions (`tests/test_in_blender.py`).

---

## [0.2.0] — 2026-11-27
### Added
* **Direct Internet P2P via Iroh (`dumbpipe v0.40.2`):** 1-click **Host P2P Room & Copy Link** (`stagesync://p2p/...`) and **Paste & Join** for end-to-end encrypted QUIC P2P collaboration across Windows, macOS, and Linux — no login, no VPS, no Tailscale, and no router port forwarding.
* **Chunked Binary Asset Streaming & Local Per-Room Cache:** 1 MB SHA-256 verified chunked streaming (`blob_put_chunk`, `blob_announce`, `blob_chunk`) with local per-room disk caching (`<temp>/stagesync_cache/`).
* **Smart Large-Asset Auto-Download Threshold:** Configurable cutoff (default `25 MB`); smaller assets auto-download silently while huge HDRIs, videos, or linked `.blend` libraries appear under **Large Assets** with 1-click **Get** / **All** download buttons and automatic re-linking upon completion.
* **Custom Fonts & 3D Text (`FONT`):** Auto-syncs `.ttf`/`.otf` font files and 3D Text objects across Windows, macOS, and Linux (`handlers/fonts.py`).
* **Large HDRIs, Movie Textures & Audio Clips:** Chunked disk-backed streaming for `.exr`/`.hdr` environments, movie textures (`handlers/images.py`), and `bpy.data.sounds` audio clips (`handlers/sounds.py`).
* **Linked External `.blend` Asset Libraries:** Auto-Sync mode (streams linked `.blend` files into the local room cache, remaps OS path separators, and reloads) plus Shared-Folder mode for Drive/Dropbox/Syncthing teams (`handlers/libraries.py`).
* **Dedicated Per-OS Extension Releases:** Automated GitHub Actions builds for `windows_x64`, `macos_arm64`, `macos_x64`, and `linux_x64` pre-bundling the matching Iroh `dumbpipe` binary.

---

## [0.1.0] — 2026-11-27
### Added
* **Initial Clean-Room Release for Blender 5.3+:** Native Blender Extension (`blender_manifest.toml`, Python 3.13, GPL-3.0-or-later) paired with a decoupled MIT-licensed `asyncio` room server (`server/stagesync_server/`).
* **Core Scene Sync Handlers:** Collections & Hierarchy, Objects & Transforms, Meshes & UVs (NumPy bulk `foreach_get`/`foreach_set`), Materials & Shader Node Trees, Packed Image Textures, Cameras & Lights, Armatures & Pose Bones, Blender 5.x Slotted Actions / ChannelBags, Object Modifiers, and Blender 5.x Grease Pencil v3.
* **Collaboration Ergonomics:** Modern `gpu` 3D Viewport collaborator camera cones & name tags, 1-click **Jump to Teammate's View**, **Soft Object Locking**, **Viewer-Only Mode**, compacted late-joiner room snapshots, optional room passwords, and embedded 1-click LAN hosting.
* **Automated Blender 5.3 CI:** Headless Blender 5.3.0 round-trip sync testing and official `blender --command extension build` validation in GitHub Actions.
