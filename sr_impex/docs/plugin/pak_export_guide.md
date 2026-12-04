# Export a PAK package

Use a PAK to bundle a model and its exported resources in one game archive.
Keep your working `.blend` for editing.

## Export

1. Select a mesh belonging to your model or building.
2. Open **File → Export → BattleForge Package (.pak)**.
3. Check **Model Filename**. This is the DRS or BMG filename inside the package.
   The PAK itself can have a different filename.
4. Check **Folder in PAK**. Imported game models fill this automatically. For a
   new model, enter the folder used by your project's game resource entry.
5. Keep **External Resources → Local + Custom**. Keep **Include Animation Files**
   enabled for animated models.
6. Choose an output folder outside your game installation and click **Export**.

For example, model filename `unit_example.drs` and folder
`bf1/gfx/units/custom/example` produce the resource path
`bf1/gfx/units/custom/example/unit_example.drs` inside the PAK.

Building packages include all assigned states, including hidden ones. Shared
textures are included once. Custom effects and other additional resources are
placed at their game paths automatically.

## Use the package

Install the PAK using your project's game asset workflow. The game resource
entry must point to the model's path inside the archive. A new model still
needs its game resource entry; packaging alone does not create one.

Restart the Map Editor or game after installing an updated package. Keep using
your `.blend` to make changes and export the PAK again.

Use the ordinary DRS/BMG export when you need separate files for editing or
inspection in other tools.

??? tip "Advanced: external resources"
    **Local + Custom** includes local model resources and your custom or edited
    dependencies. Unchanged global game effects and sounds remain references
    to the installed game files.

    **All References** also includes unchanged global dependencies and can
    produce a much larger PAK. Check that you may share any game assets included.

    **Model Files Only** omits dependency packaging. Use it when the required
    external resources are already available in the target game setup.
