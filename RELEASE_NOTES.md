# SR-ImpEx 4.1.0

Native PAK export for Blender 4.5 LTS and 5.0 on Windows.

## New: export one PAK

Select a model and open **File > Export > BattleForge Package (.pak)**.

- Export a DRS model or a complete BMG building with its assigned states,
  textures, animation files and packaged dependencies.
- Imported game models fill their internal folder automatically. New models
  let you choose the folder used by the game resource entry.
- The PAK filename and the model filename are independent.
- Additional global resources are placed directly at their game paths.
- Shared files are deduplicated; conflicting contents at one archive path are
  rejected. Export manifests are excluded from the game archive.
- Archives are written atomically and every member is verified before replacing
  an existing PAK. Original game files remain unchanged.

The writer follows the native PAK v1 format verified against the engine's
reader/writer. The archive uses raw member data and a compressed directory.
Install it using your project's asset workflow; new models still need their
normal game resource entries. Keep the `.blend` for editing, or use ordinary
DRS/BMG export when you need separate files.

## Validation

- 223 automated tests, including native header/directory bytes, resource paths,
  conflict detection, source protection and failed-write recovery.
- Blender 4.5.3 LTS and 5.0.1 exports of static models and buildings with multiple
  states, shared textures and independent archive/model filenames.
- A real animated Bandit Artillery package, including unloaded SKA files,
  exported and read back with all 41 resources.
- Native-sample payload and decompressed directory compared with the generated
  archive. Direct in-game loading of the new PAK remains a final project test.

This release includes the building-name/shared-texture and decal-resize fixes
from v4.0.1. The original in-game scene in issue #110 still awaits visual confirmation.
The experimental Offline Forge integration remains excluded.

## Install

Install **SR-ImpEx-for-Blender-4.1.0.zip** through **Preferences > Add-ons >
Install from Disk**, then restart Blender. Matching third-party source archives
and license notices are provided separately.

PAK guide: https://maxxxel.github.io/SR-ImpEx-for-Blender/plugin/pak_export_guide/
