<p align="center">
  <img src="/sr_impex/docs/assets/images/favicon.png" alt="SR-ImpEx">
</p>

# SR-ImpEx for Blender

Create and edit BattleForge / Skylords Reborn models in Blender. Import and export
DRS models, SKA animations, BMG buildings and BMS mesh states.

## V4 release candidate

V4 is being prepared as a release candidate. Until it is published, the latest
public release remains V3.9.2. The Offline Forge integration is deferred.

- Material Editor with material-specific textures, flags and parameters.
- Animated flow, wind, refraction and environment previews, with a render setup
  added directly to your model.
- Animation Set, Locator and Effect Set editors with visual and audio previews.
- Building states, damage and debris tools, destruction XML editing, and
  export packages for modified external resources.
- Model setup, model scaling and export validation.

The native Map Editor remains the final check for effects that Blender cannot
reproduce exactly. See each artist guide for its preview limits.

## Installation

Use Blender **4.5 LTS or 5.0** on Windows. The included DDS and audio conversion
tools are Windows executables.

1. Download the **SR-ImpEx-for-Blender-*.zip** asset from
   [GitHub Releases](https://github.com/Maxxxel/SR-ImpEx-for-Blender/releases).
   Use the add-on ZIP, rather than GitHub's automatic source archive.
2. In Blender, open **Edit > Preferences > Add-ons**.
3. Open the menu at the top right and choose **Install from Disk**.
4. Select the ZIP and enable **SR-ImpEx**. Restart Blender when replacing an older version.
5. Set your Skylords Reborn installation folder in the add-on preferences for
   game textures, effects and audio.

## Create or edit a model

1. Import an existing model through **File > Import > Battleforge Model**, or
   use **DRS Editor > Model Setup** for your own mesh.
2. Select a mesh. In **Material Editor**, create a DRS material and load its textures.
3. Add a collision shape if the object should block units.
4. Export through **File > Export > BattleForge Model (.drs)**. Buildings and
   animations have their own entries in the same export menu.

Follow the [Object Guide](https://maxxxel.github.io/SR-ImpEx-for-Blender/plugin/object_creation_guide/)
for GameOrientation, materials, collisions and export. The
[artist guides](https://maxxxel.github.io/SR-ImpEx-for-Blender/)
also cover units, buildings, animations and effects.

## Development and packaging

Build the installable ZIP from a committed revision:

```console
python tools/build_release.py
```

The package includes the add-on and applicable license notices. Local experiments,
research documents, obsolete asset libraries and the Offline Forge integration
are excluded. Artist guides are published separately on GitHub Pages.

The **Prepare release** GitHub Actions workflow creates a draft prerelease by
default. A push to master does not publish a release automatically.

Report bugs through [GitHub Issues](https://github.com/Maxxxel/SR-ImpEx-for-Blender/issues),
including your Blender version and the import or export error.

## License

See [license](license) for the current project terms and the notices distributed
with third-party components. The project license and bundled dependency/asset
permissions still require review before a public V4 release. The updater carries
its own GPL-2.0-or-later notices; those are included in the add-on package.
