# SR-ImpEx 4.0.1

Bug fixes for building exports and resized terrain decals. Compatible with
Blender 4.5 LTS and 5.0 on Windows.

## Fixed

- **Building filenames (#120):** retain imported module and decal references.
  New resources use `Module0`, `Module1`, etc., and `_decal` rather than `cell###`
  and `_ground`. Renaming the building updates matching resource prefixes.
- **Shared textures (#120):** retain existing texture names and original DDS
  bytes. Generated maps use the building name, shared maps are written once,
  and the first mesh no longer adds an unnecessary `_0`. Different images
  receive distinct names rather than overwriting each other.
- **Resized decals (#110):** update projection anchors along with verified
  geometry transformations, including applied scale. New mesh files initialize
  anchors from their actual bounds instead of a default unit square.
- **Construction dependencies:** recognize Construction locators when packaging
  resources, and resolve ambiguous building/FX mesh names in the construction
  context. Texture conversion caches are scoped to one complete export.

## Validation

- 216 automated tests.
- Targeted building naming, DDS preservation, shared generated maps and decal
  scale/rotation/translation export checks in Blender 4.5.3 LTS and 5.0.1.
- Real Heal Well and Bandit Artillery building exports, including state resources,
  collision, animations and SKA files; all 57 material profiles checked in Blender 5.
- Static-decal placement verified against the engine consumer in Ghidra.

The original in-game scene reported in #110 still needs visual confirmation.
The correction preserves source projection data when an edited mesh no longer
provides a verifiable correspondence, for example after ambiguous UV changes.
Keep the original UV layout while resizing an imported decal.

## Install

Install **SR-ImpEx-for-Blender-4.0.1.zip** through **Preferences > Add-ons >
Install from Disk**, then restart Blender. Use this add-on ZIP rather than
GitHub's source archive or the optional third-party source archive.

Existing `.blend` projects remain supported. Original game files are read only.
The experimental Offline Forge integration remains excluded.

Artist guides: https://maxxxel.github.io/SR-ImpEx-for-Blender/
