# SR-ImpEx 4.0.0

V4 for Blender 4.5 LTS and 5.0 on Windows.

## Artist tools

- Material-specific controls and texture channels, animated flow and wind,
  refraction and environment previews, and a render setup attached to the model.
- Compact Animation Set and Locator editors; clip settings and optional SKA events.
- Effect Set and locator effect previews, audio variants and playback controls.
- Building damage states, debris and destruction XML editing.
- Model scaling, export checks and packages containing modified external resources.
- Updated artist guides with screenshots and advanced animation, effects and IK tutorials.

## Install

Download **SR-ImpEx-for-Blender-4.0.0.zip** and install it through Blender's
**Preferences > Add-ons > Install from Disk**. Enable **SR-ImpEx** and configure
the Skylords Reborn folder. Restart Blender if replacing an older add-on.

Export from **File > Export**. Keep **AdditionalFiles** beside an exported model
when sharing or reopening it in Blender.

## Scope and known limits

- The experimental Offline Forge integration is excluded from this release.
- Blender previews do not reproduce every native rendering or gameplay feature.
  The guides describe the remaining limits and native-editor checks.
- Game assets are read from your installation; exporting a model does not grant
  redistribution rights to referenced game content.

## License and source

SR-ImpEx's add-on code is now licensed under **GPL-3.0-or-later**. Original
updater and third-party notices are included. Matching audio-library sources
and build instructions are supplied in **SR-ImpEx-third-party-sources-4.0.0.zip**;
this separate archive is optional and is not the add-on installer.

The installable add-on ZIP excludes local experiments, research documents and
obsolete asset libraries. Artist guides are available at
https://maxxxel.github.io/SR-ImpEx-for-Blender/.

## Validation

- 205 automated tests for formats, materials, animation, effects, resources and packaging.
- ZIP installation, registration, model setup, cubemap creation, export and readback
  in Blender 4.5.3 LTS and 5.0.1.
- All 57 material profiles and saved-material migration checked in both Blender versions.
- Public guide build and search verified to exclude research documents.
