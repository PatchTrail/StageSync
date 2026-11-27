# StageSync — Free Open-Source Real-Time Collaboration for Blender 5.3+

**StageSync** is a clean-room, open-source multiplayer collaboration extension and standalone room server built from the ground up for **Blender 5.3** (Python 3.13, native Extensions format, modern `gpu` viewport overlays).

---

## Features
* **1-Click Host or Join:** Click **Host Room** right inside Blender for instant LAN/VPN sessions, or run the lightweight standalone Python server (`server/`) on any VPS or home PC.
* **Real-Time Scene Sync (All Toggleable):**
  * Collections & nested scene hierarchy
  * Objects, Transforms, Parenting & Visibility
  * Meshes & UVs (fast bulk NumPy binary frames)
  * Materials & Shader Node Trees
  * **Auto-Sending Texture Images** (SHA-256 deduplicated so everyone sees identical textures with zero missing pink images)
  * Cameras & Lights (including Active Camera)
  * Blender 5.x **Slotted Actions / ChannelBags** animation keyframes + optional timeline frame sync
  * Armatures (EditBones) & Pose Bones
  * Object Modifiers
  * Blender 5.x **Grease Pencil v3** layers, frames & strokes
* **Live Collaborator Presence (`gpu` Overlay):** Colored 3D wireframe camera cones, floating teammate names, and 1-click **"Jump to Teammate's View"**.
* **Soft Object Locking & Viewer-Only Mode:** Automatically soft-locks selected objects to prevent accidental overwrites and lets art directors/reviewers fly around safely without mutating the scene.
* **Compacted Late-Joiner Snapshots:** Anyone joining mid-session immediately gets the clean latest state of the room.

---

## Quick Install (Blender 5.3)
1. Download **`stagesync-0.1.0.zip`** from the [Releases page](../../releases).
2. Drag and drop the `.zip` into Blender 5.3 *(or **Edit -> Preferences -> Get Extensions -> Install from Disk**)*.
3. Press **`N`** in the 3D Viewport -> open the **`StageSync`** tab.
4. Click **Host Room** (or enter a server IP & room name and click **Join Room**).

---

## Running the Standalone Server (Optional — MIT Licensed)
Requires Python 3.11+ with **zero external packages**:
```bash
cd server
python -m stagesync_server --host 0.0.0.0 --port 8765
```

---

## Licensing
* **Blender Extension (`extension/`):** `GPL-3.0-or-later`
* **Room Server & Wire Protocol (`server/`):** `MIT` (free to connect non-GPL apps, game engines, or web viewers)

See [`CONTRIBUTING.md`](CONTRIBUTING.md) to add new sync handlers or iterate on StageSync!
