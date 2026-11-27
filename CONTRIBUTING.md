# Contributing to StageSync

StageSync is designed to be simple and modular so Blender contributors can add new synced data types without touching the networking core.

## Adding a New Sync Handler (~50 Lines)
1. Create a new file in `extension/stagesync/handlers/my_type.py` subclassing `BaseSyncHandler` (`handlers/base.py`):
   * `entity_type`: short string identifier (e.g. `"curve"` or `"world"`).
   * `pref_flag`: boolean toggle attribute name on `StageSyncSettings` (`ui/props.py`).
   * `iter_local(ctx)`: yield local Blender data-blocks to sync.
   * `find_by_uid(uid)`: find a data-block by its `stagesync_uid` attribute.
   * `serialize(item, ctx)`: return `(json_dict, optional_binary_bytes)`.
   * `apply(uid, data, binary, ctx)`: create or update the data-block in Blender.
   * `delete(uid, ctx)`: remove the data-block when deleted remotely.
2. Register your handler in dependency order inside:
   * `extension/stagesync/handlers/__init__.py`
   * `SYNC_ORDER` in `server/stagesync_server/protocol.py` & `extension/stagesync/core/protocol.py`
3. Add a round-trip test case in `tests/test_in_blender.py`.

## Blender 5.3 Coding Guidelines
* Never use legacy dict-style access on `bpy.props` properties — always use attribute access.
* Always use exact uppercase RNA enum identifiers (e.g. `"OBJECT"`, `"AREA"`, `"PERSP"`).
* Keep the extension **pure Python** (stdlib + Blender's bundled `numpy`) so it installs cleanly across Windows, macOS, and Linux without compiled wheel issues.
* Never use removed `bgl` — use `gpu` and `gpu_extras.batch`.

## Running Tests
* **Pure-Python server & protocol tests (no Blender required):**
  ```bash
  python -m unittest discover -s tests -p "test_server_*.py" -v
  ```
* **Full Blender 5.3 integration tests:**
  ```bash
  blender --background --factory-startup --python-exit-code 1 --python tests/test_in_blender.py
  ```
