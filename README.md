# StageSync — Free Open-Source P2P Collaboration for Blender 5.3+

**StageSync** is a clean-room, free, and open-source real-time multiplayer extension for **Blender 5.3+** — built so teammates on **Windows, macOS, and Linux** can edit the same project together over the internet with a **1-click shareable invite link** (powered by **Iroh** P2P — no login, no VPS, no Tailscale, no router port forwarding).

---

## Which File Should I Download?

Download your OS zip from the **[Releases page](../../releases)**:
* **Windows PC** → `stagesync-0.3.0-windows_x64.zip`
* **Mac (M1 / M2 / M3 / M4 Apple Silicon)** → `stagesync-0.3.0-macos_arm64.zip`
* **Older Intel Mac** → `stagesync-0.3.0-macos_x64.zip`
* **Linux** → `stagesync-0.3.0-linux_x64.zip`

*(Optional: `stagesync-server-0.3.0.zip` is only needed if you want to run an always-on dedicated server on a cloud VPS — regular artists can ignore it!)*

---

## Quick Start (30 Seconds)
1. Drag and drop your `.zip` directly into **Blender 5.3** *(or **Edit → Preferences → Get Extensions → Install from Disk**)*.
2. Press **`N`** in the 3D Viewport and open the **`StageSync`** tab.
3. **Host:** Click **Host P2P Room & Copy Link** — paste the `stagesync://p2p/...` link to teammates.
4. **Teammates:** Click **Paste & Join** — works across Windows, Mac, and Linux immediately!

---

## Features
* **Direct Encrypted P2P (Iroh `dumbpipe`):** Automatic NAT hole punching + seamless encrypted relay fallback, zero accounts or logins, plus classic **Direct / LAN Server** mode for local studios or dedicated VPS hosting.
* **Complete Cross-OS Scene & Asset Sync (All Toggleable):**
  * Collections & nested scene hierarchy
  * Objects, Transforms, Parenting & Visibility
  * **Meshes & UVs + Stream Mesh Edits Live:** Fast bulk NumPy frames + optional live Edit Mode streaming so teammates in Object Mode or Viewer-Only mode watch vertices/extrusions deform in real time (auto-caps at 50k verts for smooth heavy sculpts)
  * Materials & Shader Node Trees
  * **Textures, Large HDRIs & Movie Textures** (1 MB chunked streaming + per-room local disk cache)
  * **Custom Fonts & 3D Text (`FONT`)** (auto-sends `.ttf`/`.otf` across OSes)
  * **Audio / Sound Clips** (`bpy.data.sounds`)
  * **Linked External `.blend` Libraries** (Auto-Sync OS path remapping + Shared-Folder mode for Drive/Dropbox/Syncthing)
  * Cameras & Lights (including Active Camera)
  * Blender 5.x **Slotted Actions / ChannelBags** animation keyframes + optional timeline frame sync
  * Armatures (EditBones) & Pose Bones
  * Object Modifiers
  * Blender 5.x **Grease Pencil v3** layers, frames & strokes
* **Smart Large-Asset Control:** Assets up to **25 MB** (adjustable) auto-download silently; huge HDRIs, videos, or linked `.blend` libraries show up under **Large Assets** with a 1-click **Get** button so teammates on slower internet stay in control.
* **Live Collaborator Presence (`gpu` Overlay):** Colored 3D camera cones, floating names, 1-click **Jump to Teammate's View**, **Soft Object Locking**, and **Live Viewer-Only ↔ Can Edit switching** (no disconnecting needed).

---

## Licensing
* **Blender Extension (`extension/`):** `GPL-3.0-or-later`
* **Standalone Room Server & Wire Protocol (`server/`):** `MIT`
* **Bundled Iroh `dumbpipe` Binary:** `MIT OR Apache-2.0` (`n0-computer/dumbpipe`)

See [`CONTRIBUTING.md`](CONTRIBUTING.md) to add new sync handlers or iterate on StageSync, and [`CHANGELOG.md`](CHANGELOG.md) for the full release history!
