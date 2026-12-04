# ----------------------------------------------------
# Auto-Update Integration: Import updater ops
# ----------------------------------------------------
import os
from os.path import dirname, realpath
import bpy
from bpy.props import StringProperty, BoolProperty, EnumProperty, IntProperty
from bpy_extras.io_utils import ImportHelper, ExportHelper
from sr_impex.core.profiler import print_profiling_report
from .blender.editors.obb_debug import (
    DRS_OT_debug_obb_tree,
    register_obb_debug_properties,
    unregister_obb_debug_properties,
)
from .utilities.drs_utility import (
    load_drs,
    save_drs,
    create_new_bf_scene,
)
from .utilities.bmg_utility import load_bmg, save_bmg
from .utilities.ska_utility import export_ska, get_actions
from .updater import addon_updater_ops
from .blender.editors import locator_editor
from .blender.editors import animation_set_editor
from .blender.editors import material_flow_editor
from .blender.editors import material_editor
from .blender import battleforge_preview
from .blender import asset_preferences
from .blender import model_check
from .blender import model_size
from .blender import external_resources
from .blender import pak_export
from .blender.editors import effect_set_editor
from .blender.editors import bmg_state_editor, building_editor
from .blender.editors import ska_editor
from .blender.editors import bms_editor
from .blender.editors import environment_cubemap_editor

bl_info = {
    "name": "SR-ImpEx",
    "author": "Maxxxel",
    "description": "Import and export BattleForge models, animations, buildings and native PAK packages.",
    "blender": (4, 5, 0),
    "version": (4, 1, 0),
    "location": "File > Import",
    "warning": "",
    "category": "Import-Export",
    "tracker_url": "",
}

IS_DEV_VERSION = False
resource_dir = dirname(realpath(__file__)) + "/resources"


def update_filename(self, context):
    if self.action and self.action != "None":
        # Ensure we are currently in FILE_BROWSER space
        if context.space_data and context.space_data.type == "FILE_BROWSER":
            params = context.space_data.params
            if params:
                params.filename = bpy.path.ensure_ext(self.action, ".ska")


_SKA_ACTION_ITEMS = {}


def available_actions(self, context):
    from .utilities.artist_context import find_model
    context = context or bpy.context
    uid=getattr(self,'target_uid','')
    if uid:
        from .blender.export_validation import target_model
        try:root=target_model(context,'DRS',uid)
        except ValueError:root=None
    else:root = bpy.data.collections.get(getattr(self, 'target_collection', '')) or find_model(context, kind='DRS')
    actions = get_actions(root) if root else []

    # If no actions are available, provide a default fallback
    if not actions:
        return _SKA_ACTION_ITEMS.setdefault((), [("None", "No animations available", "")])

    # Otherwise, dynamically construct the EnumProperty items
    return _SKA_ACTION_ITEMS.setdefault(tuple(actions), [(act, act, "") for act in actions])


MIP_MAP_ITEMS = [
    (
        "auto",
        "Full Chain",
        "Generate all smaller texture levels down to 1 x 1; recommended for normal game assets",
    ),
    (
        "none",
        "Base Level Only",
        "Write only the full-size texture; use for a deliberate texture test rather than normal game assets",
    ),
]
from .utilities.asset_package import DEPENDENCY_ITEMS
for _level in range(1, 21):
    MIP_MAP_ITEMS.append(
        (
            str(_level),
            f"Up to {_level} Levels",
            (
                f"Generate up to {_level} levels. Final value is clamped per image size "
                "(for example 256x256 allows up to 9 levels down to 1x1)."
            ),
        )
    )


_MENUES_ATTACHED = False


def _attach_menus_idempotent():
    global _MENUES_ATTACHED
    if _MENUES_ATTACHED:
        return
    # Remove old callbacks if they exist (safe if they don't)
    try:
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    try:
        bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    # Append once
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)
    _MENUES_ATTACHED = True


def _detach_menus_safely():
    global _MENUES_ATTACHED
    try:
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    try:
        bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    # pylint: disable=broad-exception-caught
    except Exception:
        pass
    _MENUES_ATTACHED = False


# ----------------------------------------------------
# Addon Preferences: A nice menu for update settings
# ----------------------------------------------------
class MyAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    auto_check_update: BoolProperty(
        name="Auto-check for Update",
        description="If enabled, auto-check for updates using an interval",
        default=False,
    )  # type: ignore
    updater_interval_months: IntProperty(
        name="Months",
        description="Number of months between checking for updates",
        default=0,
        min=0,
    )  # type: ignore
    updater_interval_days: IntProperty(
        name="Days",
        description="Number of days between checking for updates",
        default=7,
        min=0,
    )  # type: ignore
    updater_interval_hours: IntProperty(
        name="Hours",
        description="Number of hours between checking for updates",
        default=0,
        min=0,
        max=23,
    )  # type: ignore
    updater_interval_minutes: IntProperty(
        name="Minutes",
        description="Number of minutes between checking for updates",
        default=0,
        min=0,
        max=59,
    )  # type: ignore
    skylords_root: StringProperty(
        name="Skylords Reborn Folder",
        description="Game installation used to find preview assets and packages",
        subtype="DIR_PATH",
        default="",
        update=asset_preferences.changed,
    )  # type: ignore
    effects_folder: StringProperty(
        name="Effects Folder",
        description="Optional folder containing loose effects; overrides game assets for Blender previews",
        subtype="DIR_PATH", default="",update=asset_preferences.changed,
    )  # type: ignore

    def draw(self, context):
        layout = self.layout
        addon_updater_ops.check_for_update_background()
        # Add path picker on top
        box = layout.box()
        box.label(text="Asset Library", icon="ASSET_MANAGER")
        box.prop(self, "skylords_root")
        box.prop(self, "effects_folder")
        box.operator('drs.effect_refresh_library', text='Refresh Effect Library', icon='FILE_REFRESH')
        # existing updater UI
        addon_updater_ops.update_settings_ui(self, context)
        addon_updater_ops.update_notice_box_ui(self, context)


class ImportBFModel(bpy.types.Operator, ImportHelper):
    """Import a Battleforge drs/bmg file"""

    bl_idname = "import_scene.drs"
    bl_label = "Import DRS/BMG"
    filename_ext = ".drs;.bmg"
    # this one needs to be named exactly 'filepath' for ExportHelper
    filepath: StringProperty(
        name="File Path",
        description="DRS model or BMG building file to import",
        maxlen=1024,
        subtype="FILE_PATH",
    )  # type: ignore
    filter_glob: StringProperty(
        default="*.drs;*.bmg", options={"HIDDEN"}, maxlen=255
    )  # type: ignore
    apply_transform: BoolProperty(
        name="Use Blender Orientation",
        description="Create GameOrientation to display game coordinates in Blender's axes. Keep enabled for normal editing; disable only when working in raw game coordinates",
        default=True,
    )  # type: ignore
    clear_scene: BoolProperty(
        name="Clear Existing Content", description="Remove all collections and animation Actions in this Blender file, and the current scene's objects, before importing. Turn off to keep existing work, including other scenes", default=True
    )  # type: ignore
    create_size_reference: BoolProperty(
        name="Create Size References",
        description="Creates multiple size references in the scene",
        default=False,
    )  # type: ignore
    import_collision_shape: BoolProperty(
        name="Collision Shapes",
        description="Load editable collision primitives. Imported collision data is retained when the shapes are not loaded",
        default=True,
    )  # type: ignore
    import_s0_collision_shapes: BoolProperty(
        name="Intact-State Collision Shapes",
        description="Also load each building cell's intact-state collision shapes. Building-wide and damaged-state shapes are covered by Collision Shapes",
        default=False,
    )  # type: ignore
    import_animation: BoolProperty(
        name="Animation Clips", description="Load SKA clips referenced by the model's Animation Set for editing and playback", default=True
    )  # type: ignore
    import_all_supported_animations: BoolProperty(
        name="Other Clips in Folder",
        description="Also read SKA files beside the DRS that its Animation Set does not reference; this can load many additional clips",
        default=False,
    )  # type: ignore
    smooth_animation: BoolProperty(
        name="Preserve Curve Tangents",
        description="Use the source tangents for cubic animation curves. Disabling this imports those curves as linear segments",
        default=True,
    )  # type: ignore
    import_ik_atlas: BoolProperty(
        name="Editable Bone IK Limits",
        description="Create editable bone angle limits from the game's procedural IK settings. Stored IK data is retained even when this is off",
        default=True,
    )  # type: ignore
    import_debris: BoolProperty(
        name="Debris Geometry", description="Load building debris resources for inspection; use Damage Preview to play destruction", default=True
    )  # type: ignore
    import_environment_cubemap: BoolProperty(
        name="Environment Map Helper",
        description="Create an environment helper cube when an _env texture is present",
        default=True,
    )  # type: ignore
    import_modules: BoolProperty(
        name="Attached Model Parts",
        description="Load model geometry referenced by DRS locators. Locator and effect references are retained when off; play effects through Locator Editor",
        default=True,
    )  # type: ignore
    import_construction: BoolProperty(
        name="Construction Geometry",
        description="Load building construction model parts; persistent FX are previewed separately in Locator Editor",
        default=True,
    )  # type: ignore
    import_geomesh: BoolProperty(
        name="Query Mesh (CGeoMesh)",
        description="Import additional geometry mesh data.",
        default=False,
    )  # type: ignore
    import_obbtree: BoolProperty(
        name="OBB Tree",
        description="Import additional OBB tree data.",
        default=False,
    )  # type: ignore
    limit_obb_depth: IntProperty(
        name="Tree Depth",
        description="Limit the depth of the OBB tree.",
        default=5,
        min=1,
        max=1000,
    )  # type: ignore
    import_bb: BoolProperty(
        name="Mesh Bounds",
        description="Import additional axis-aligned bounding box data.",
        default=False,
    )  # type: ignore
    use_control_rig: BoolProperty(
        name="Experimental Control Rig",
        description="Create an additional control rig for IK work. Bake its motion onto the deform rig before exporting",
        default=False,
    )  # type: ignore

    def draw(self, context):
        layout = self.layout
        layout.use_property_decorate = False
        extension = os.path.splitext(self.filepath)[1].lower()
        building = extension == '.bmg'
        drs = extension != '.bmg'
        layout.label(text="Import Model", icon="IMPORT")
        layout.prop(self, "clear_scene")
        layout.separator()
        layout.prop(self, "import_animation")
        layout.prop(self, "import_collision_shape")
        if building:
            row = layout.row()
            row.enabled = self.import_collision_shape
            row.prop(self, "import_s0_collision_shapes")
        header, body = layout.panel('sr_import_parts', default_closed=True)
        header.label(text='Building Parts' if building else 'Attached Model Parts')
        if body:
            if drs:body.prop(self, 'import_modules')
            if building:
                body.prop(self, 'import_construction')
                body.prop(self, 'import_debris')
        header, body = layout.panel('sr_import_advanced', default_closed=True)
        header.label(text='Advanced Import Options')
        if body:
            body.prop(self, 'apply_transform')
            if drs:
                row = body.row();row.enabled = self.import_animation
                row.prop(self, 'import_all_supported_animations')
                body.prop(self, 'import_environment_cubemap')
            row = body.row();row.enabled = self.import_animation
            row.prop(self, 'smooth_animation')
            body.prop(self, 'import_ik_atlas')
            body.prop(self, 'use_control_rig')
        if drs:
            header, body = layout.panel('sr_import_debug', default_closed=True)
            header.label(text='Debug Geometry')
            if body:
                body.prop(self, 'import_geomesh')
                body.prop(self, 'import_obbtree')
                row = body.row();row.enabled = self.import_obbtree
                row.prop(self, 'limit_obb_depth')
                body.prop(self, 'import_bb')

    def execute(self, context):
        keywords: list = self.as_keywords(
            ignore=("filter_glob", "clear_scene", "create_size_reference")
        )
        keywords["import_collision_shape"] = self.import_collision_shape
        keywords["import_s0_collision_shapes"] = self.import_s0_collision_shapes
        keywords["import_animation"] = self.import_animation
        keywords["import_all_supported_animations"] = (
            self.import_all_supported_animations
        )
        keywords["smooth_animation"] = self.smooth_animation
        keywords["import_ik_atlas"] = self.import_ik_atlas
        keywords["use_control_rig"] = self.use_control_rig
        keywords["import_modules"] = self.import_modules
        keywords["import_construction"] = self.import_construction
        keywords["import_debris"] = self.import_debris
        keywords["import_environment_cubemap"] = self.import_environment_cubemap

        if self.clear_scene:
            from .blender.effect_preview import clear as clear_effect_preview
            clear_effect_preview(context.scene)
            # Delete all collections
            for collection in bpy.data.collections:
                bpy.data.collections.remove(collection)
            # Also clean all actions
            for action in bpy.data.actions:
                bpy.data.actions.remove(action)
            bpy.ops.object.select_all(action="SELECT")
            bpy.ops.object.delete(use_global=False)
            # Purge unused data blocks
            bpy.ops.outliner.orphans_purge(do_recursive=True)

        # Check if the file is a DRS or a BMG file
        if self.filepath.endswith(".drs"):
            keywords.pop("import_debris")
            keywords.pop("import_construction")
            keywords.pop("import_s0_collision_shapes")
            try:status=load_drs(context, **keywords)
            except (OSError,ValueError) as exc:
                self.report({'ERROR'},str(exc));return {'CANCELLED'}
            print_profiling_report()
            return status
        elif self.filepath.endswith(".bmg"):
            keywords.pop("import_all_supported_animations")
            keywords.pop("import_modules")
            keywords.pop("import_environment_cubemap")
            try:status=load_bmg(context, **keywords)
            except (OSError,ValueError) as exc:
                self.report({'ERROR'},str(exc));return {'CANCELLED'}
            print_profiling_report()
            return status
        else:
            self.report({"ERROR"}, "Unsupported file type")
            return {"CANCELLED"}


class ExportDRSModel(bpy.types.Operator, ExportHelper):
    """Export a Battleforge drs file"""

    bl_idname: str = "export_scene.drs"
    bl_label: str = "Export DRS"
    filename_ext: str = ".drs"
    target_uid: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    dependency_mode:EnumProperty(name='External Resources',items=DEPENDENCY_ITEMS,default='CUSTOM')
    bl_description='Export the selected Skylords model and its textures; the model is detected from its mesh or collection'
    advanced_options: BoolProperty(name='Advanced Export Options',default=False,options={'SKIP_SAVE'},
        description='Show mesh preparation and diagnostic options; the defaults suit most static objects')

    # this one needs to be named exactly 'filepath' for ExportHelper
    filepath: StringProperty(
        name="File Path",
        description="Filepath used for exporting the DRS",
        maxlen=1024,
        subtype="FILE_PATH",
    )  # type: ignore
    filter_glob: StringProperty(
        # type: ignore # ignore
        default="*.drs;",
        options={"HIDDEN"},
        maxlen=255,
    )
    split_mesh_by_uv_islands: BoolProperty(
        # type: ignore # ignore
        name="Split UV Seams",
        description="Separate vertices at UV seams in the export copy; keep enabled unless you have prepared the seams yourself",
        default=True,
    )
    flip_normals: BoolProperty(
        # type: ignore # ignore
        name="Flip Face Normals",
        description="Reverse exported face direction only when faces are confirmed inside-out. Blue in Blender Face Orientation normally means outward-facing",
        default=False,
    )
    keep_debug_collections: BoolProperty(
        # type: ignore # ignore
        name="Keep Export Copy",
        description="Keep the prepared export copy for debugging instead of removing it",
        default=False,
    )
    model_type: EnumProperty(
        name="Model Type",
        description="Select the model type",
        items=[
            ("StaticObjectNoCollision", "Static Object (no collision)", "An unrigged prop without exported collision primitives"),
            ("StaticObjectCollision", "Static Object (with collision)", "An unrigged prop with its fitted collision shapes"),
            ("AnimatedObjectNoCollision", "Animated Object (no collision)", "An animated prop without collision; exports Idle mappings rather than unit attack or cast jobs"),
            ("AnimatedObjectCollision", "Animated Object (with collision)", "An animated prop with collision; exports Idle mappings rather than unit attack or cast jobs"),
            ("AnimatedUnit", "Unit", "A rigged unit with its animation mappings"),
        ],
        default="StaticObjectNoCollision",
    )  # type: ignore
    export_all_ska_actions: BoolProperty(
        name="Include Animation Files",
        description="Export every clip referenced by AnimationSet, markers and EffectSet, including clips not loaded in Blender. Required when Model Size is changed",
        default=True,
    )  # type: ignore
    set_model_name_prefix: EnumProperty(
        name="Clip Filenames",
        description="Choose how exported animation files are named; model references are updated to match",
        items=[
            ("none", "No Prefix", "Export SKA actions without any prefix: idle.ska"),
            ("model_name", "Model Name Prefix", "Prefix SKA actions with the model name: new_model_idle.ska"),
            ("folder_name", "Folder Name Prefix", "Prefix SKA actions with the folder name: new_model_folder_idle.ska"),
            ("keep_existing", "Keep Imported Names", "Keep existing prefixes of imported SKA actions: skel_human_2h_idle.ska"),
        ],
        default="none",
    )  # type: ignore
    auto_fix_quad_faces: BoolProperty(
        name="Triangulate Faces",
        description="Convert polygon faces to triangles in the export copy; the original mesh stays editable",
        default=True,
    )  # type: ignore
    export_tangents: BoolProperty(
        name="Write Curve Tangents",
        description="Write cubic curve slopes. Disable only to compare zero-tangent curves; choose Hold or Linear in Clip Settings to change interpolation",
        default=True,
    )  # type: ignore
    mip_maps: EnumProperty(
        name="Texture Mipmaps",
        description=(
            "Mips are generated per image. Numeric modes are treated as a per-texture maximum "
            "and clamped to what that image can support down to 1x1"
        ),
        items=MIP_MAP_ITEMS,
        default="auto",
    )  # type: ignore

    def draw(self, context):
        layout = self.layout
        layout.label(text="Export Settings", icon="EXPORT")
        layout.label(text='Model Type')
        layout.prop(self, "model_type", text='')
        layout.separator()
        layout.label(text='External Resources');layout.prop(self,'dependency_mode',text='')
        if self.model_type.startswith('Animated'):
            layout.label(text="Animation Export", icon="ANIM_DATA")
            from .blender.export_validation import target_model
            try:root=target_model(context,'DRS',self.target_uid)
            except ValueError:root=None
            sized=bool(root and model_size.factor(root)!=1.)
            if sized:layout.label(text='All clips included at Model Size',icon='CHECKMARK')
            else:layout.prop(self, "export_all_ska_actions")
            if self.export_all_ska_actions or sized:
                layout.label(text='Clip Filenames')
                layout.prop(self, "set_model_name_prefix", text='')
        layout.prop(self,'advanced_options',toggle=True)
        if self.advanced_options:
            layout.label(text='Texture Mipmaps')
            layout.prop(self, "mip_maps", text='')
            layout.prop(self, "split_mesh_by_uv_islands")
            layout.prop(self, "flip_normals")
            layout.prop(self, "auto_fix_quad_faces")
            header, body = layout.panel('sr_drs_export_debug', default_closed=True)
            header.label(text='Debug Export')
            if body:
                body.prop(self, "keep_debug_collections")
                if self.model_type.startswith('Animated'):body.prop(self, 'export_tangents')
        from .blender.export_validation import target_model,draw_report
        try:root=target_model(context,'DRS',self.target_uid)
        except ValueError:root=None
        if root:draw_report(layout,context,root)

    def check(self, context):
        from .blender.export_validation import target_model,refresh_report
        try:
            root=target_model(context,'DRS',self.target_uid)
            if root:refresh_report(context,root,model_type=self.model_type,
                include_skas=self.export_all_ska_actions and self.model_type.startswith('Animated'),filepath=self.filepath)
        except ValueError:pass
        return super().check(context)


    def invoke(self, context, event):
        from .utilities.artist_context import find_model, suggest_drs_export_type
        root=find_model(context,kind='DRS')
        if root is None:
            self.report({'ERROR'},'Select a mesh belonging to a Skylords model before exporting.');return {'CANCELLED'}
        model_name=root.name.removeprefix('DRSModel_')
        self.target_uid=str(root.session_uid)
        self.model_type=suggest_drs_export_type(root)
        animated=self.model_type.startswith('Animated')
        if not animated:self.export_all_ska_actions=False

        # Update the file name with the model name
        self.filepath = bpy.path.ensure_ext(model_name, ".drs")
        self.check(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from .blender.export_validation import target_model,report_errors
        try:root=target_model(context,'DRS',self.target_uid)
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        if root is None:
            self.report({'ERROR'},'Select a mesh belonging to a Skylords model before exporting.');return {'CANCELLED'}
        self.filepath = bpy.path.ensure_ext(self.filepath, ".drs")
        self.check(context)
        if report_errors(self,context,root):return {'CANCELLED'}
        keywords: list = self.as_keywords(ignore=("filter_glob", "check_existing", "advanced_options", "target_uid"))
        keywords['source_root']=root
        keywords["split_mesh_by_uv_islands"] = self.split_mesh_by_uv_islands
        keywords["flip_normals"] = self.flip_normals
        keywords["keep_debug_collections"] = self.keep_debug_collections
        keywords["model_type"] = self.model_type
        keywords["export_all_ska_actions"] = self.export_all_ska_actions
        if not self.model_type.startswith('Animated'):keywords['export_all_ska_actions']=False
        keywords["set_model_name_prefix"] = self.set_model_name_prefix
        keywords["auto_fix_quad_faces"] = self.auto_fix_quad_faces
        keywords["export_tangents"] = self.export_tangents
        keywords["mip_maps"] = self.mip_maps

        # update model_name by file_path
        model_name = os.path.basename(self.filepath)
        # remove the extension
        model_name = os.path.splitext(model_name)[0]
        keywords["model_name"] = model_name

        self.filepath = bpy.path.ensure_ext(self.filepath, ".drs")

        result = save_drs(context, **keywords)
        if result == {"FINISHED"}:
            self.report({"INFO"}, "Export complete.")
        else:
            if not report_errors(self,context,root):self.report({'ERROR'},'Export failed. Check the export log.')

        print_profiling_report()

        return result


class ExportBMGModel(bpy.types.Operator, ExportHelper):
    """Export a Battleforge bmg file"""

    bl_idname: str = "export_scene.bmg"
    bl_label: str = "Export BMG"
    filename_ext: str = ".bmg"
    target_uid: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    dependency_mode:EnumProperty(name='External Resources',items=DEPENDENCY_ITEMS,default='CUSTOM')
    advanced_options: BoolProperty(name='Advanced Export Options',default=False,options={'SKIP_SAVE'},
        description='Show building overrides, texture mipmaps and mesh preparation; keep the defaults for normal export')

    # this one needs to be named exactly 'filepath' for ExportHelper
    filepath: StringProperty(
        name="File Path",
        description="Filepath used for exporting the BMG",
        maxlen=1024,
        subtype="FILE_PATH",
    )  # type: ignore
    filter_glob: StringProperty(
        # type: ignore # ignore
        default="*.bmg;",
        options={"HIDDEN"},
        maxlen=255,
    )
    split_mesh_by_uv_islands: BoolProperty(
        # type: ignore # ignore
        name="Split UV Seams",
        description="Separate vertices at UV seams in the export copy; keep enabled unless you have prepared the seams yourself",
        default=True,
    )
    flip_normals: BoolProperty(
        # type: ignore # ignore
        name="Flip Face Normals",
        description="Reverse exported face direction only when faces are confirmed inside-out. Blue in Blender Face Orientation normally means outward-facing",
        default=False,
    )
    keep_debug_collections: BoolProperty(
        # type: ignore # ignore
        name="Keep Export Copy",
        description="Keep the prepared export copy for debugging instead of removing it",
        default=False,
    )
    model_type: EnumProperty(
        name="Model Type",
        description="Select the model type",
        items=[
            ("AUTO", "Automatic (Keep Imported Setup)", "Preserve imported nodes or derive a new building layout"),
            ("StaticBuildingNoCollision", "Static Building (no collision)", "Export as static building without collision"),
            ("StaticBuildingCollision", "Static Building (with collision)", "Export as static building with collision"),
            ("AnimatedBuildingCollisionEffects", "Animated Building (with collision & effects)", "Export as animated building with collision and effects"),
            ("AnimatedBuildingCollisionNoEffects", "Animated Building (with collision, no effects)", "Export as animated building with collision but no effects"),
        ],
        default="AUTO",
    )  # type: ignore
    export_all_ska_actions: BoolProperty(
        name="Include Animation Files",
        description="Write SKA clips used by this building and its state models, including referenced clips not loaded in Blender",
        default=True,
    )  # type: ignore
    set_model_name_prefix: EnumProperty(
        name="Clip Filenames",
        description="Choose how exported animation files are named; model references are updated to match",
        items=[
            ("none", "No Prefix", "Export SKA actions without any prefix: idle.ska"),
            ("model_name", "Model Name Prefix", "Prefix SKA actions with the model name: new_model_idle.ska"),
            ("folder_name", "Folder Name Prefix", "Prefix SKA actions with the folder name: new_model_folder_idle.ska"),
            ("keep_existing", "Keep Imported Names", "Keep existing prefixes of imported SKA actions: skel_human_2h_idle.ska"),
        ],
        default="keep_existing",
    )  # type: ignore
    auto_fix_quad_faces: BoolProperty(
        name="Triangulate Faces",
        description="Convert polygon faces to triangles in the export copy; the original mesh stays editable",
        default=True,
    )  # type: ignore
    mip_maps: EnumProperty(
        name="Texture Mipmaps",
        description=(
            "Mips are generated per image. Numeric modes are treated as a per-texture maximum "
            "and clamped to what that image can support down to 1x1"
        ),
        items=MIP_MAP_ITEMS,
        default="auto",
    )  # type: ignore

    def draw(self, context):
        layout = self.layout
        layout.label(text="Export Building", icon="EXPORT")
        layout.label(text='External Resources');layout.prop(self,'dependency_mode',text='')
        from .blender.export_validation import target_model,draw_report
        try:root = target_model(context,'BMG',self.target_uid)
        except ValueError:root = None
        sized = bool(root and model_size.factor(root) != 1.)
        if sized:layout.label(text='Animation files included at Building Size',icon='CHECKMARK')
        else:layout.prop(self, "export_all_ska_actions")
        if self.export_all_ska_actions or sized:
            layout.label(text='Clip Filenames')
            layout.prop(self, "set_model_name_prefix", text='')
        layout.prop(self, 'advanced_options', toggle=True)
        if self.advanced_options:
            layout.label(text='Model Type')
            layout.prop(self, "model_type", text='')
            layout.label(text='Texture Mipmaps')
            layout.prop(self, "mip_maps", text='')
            layout.prop(self, "split_mesh_by_uv_islands")
            layout.prop(self, "flip_normals")
            layout.prop(self, "auto_fix_quad_faces")
        if root:draw_report(layout,context,root)

    def check(self, context):
        from .blender.export_validation import target_model,refresh_report
        try:
            root=target_model(context,'BMG',self.target_uid)
            if root:refresh_report(context,root,model_type=self.model_type,building=True,
                include_skas=self.export_all_ska_actions,filepath=self.filepath)
        except ValueError:pass
        return super().check(context)


    def invoke(self, context, event):
        from .utilities.building_export import find_building
        try:
            root = find_building(context)
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.filepath = bpy.path.ensure_ext(root.name.removeprefix("DRSModel_"), ".bmg")
        self.target_uid=str(root.session_uid)
        self.check(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from .blender.export_validation import target_model,report_errors
        try:root=target_model(context,'BMG',self.target_uid)
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        if root is None:
            self.report({'ERROR'},'Select a building before exporting.');return {'CANCELLED'}
        self.filepath = os.path.splitext(self.filepath)[0] + ".bmg"
        self.check(context)
        if report_errors(self,context,root):return {'CANCELLED'}
        keywords: list = self.as_keywords(ignore=("filter_glob", "check_existing", "advanced_options", "target_uid"))
        keywords['root']=root
        keywords["split_mesh_by_uv_islands"] = self.split_mesh_by_uv_islands
        keywords["flip_normals"] = self.flip_normals
        keywords["keep_debug_collections"] = self.keep_debug_collections
        keywords["model_type"] = self.model_type
        keywords["export_all_ska_actions"] = self.export_all_ska_actions
        keywords["set_model_name_prefix"] = self.set_model_name_prefix
        keywords["auto_fix_quad_faces"] = self.auto_fix_quad_faces
        keywords["mip_maps"] = self.mip_maps

        # update model_name by file_path
        model_name = os.path.basename(self.filepath)
        # remove the extension
        model_name = os.path.splitext(model_name)[0]
        keywords["model_name"] = model_name


        result = save_bmg(context, **keywords)
        if result == {"FINISHED"}:
            self.report({"INFO"}, "Export successfull.")
        else:
            if not report_errors(self,context,root):self.report({'ERROR'},'Export failed. Check the export log.')

        print_profiling_report()


        return result


class ExportSKAFile(bpy.types.Operator, ExportHelper):
    """Export a Battleforge ska animation file"""

    bl_idname: str = "export_animation.ska"
    bl_label: str = "Export Animation"
    bl_options = {"REGISTER"}
    filename_ext: str = ".ska"
    target_collection: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    target_uid: StringProperty(options={'HIDDEN','SKIP_SAVE'})

    filter_glob: StringProperty(
        # type: ignore # ignore
        default="*.ska",
        options={"HIDDEN"},
        maxlen=255,
    )

    # this one needs to be named exactly 'filepath' for ExportHelper
    filepath: StringProperty(
        name="File Path",
        description="Filepath used for exporting the SKA",
        maxlen=1024,
        subtype="FILE_PATH",
    )  # type: ignore

    # Create an enum with all the actions for the selected object
    action: EnumProperty(
        name="Action",
        description="Select the action to export",
        items=available_actions,  # Note: Pass the function, not the call result!
        update=update_filename,
    )  # type: ignore

    export_tangents: BoolProperty(
        name="Write Curve Tangents",
        description="Keep cubic curve slopes. Disable only for a zero-tangent diagnostic; use Clip Settings to change interpolation",
        default=True,
    )  # type: ignore

    def invoke(self, context, event):
        from .utilities.artist_context import find_model
        root = find_model(context,kind='DRS')
        if root is None:
            self.report({'ERROR'}, 'Select a mesh or armature belonging to the model to export its animation.')
            return {'CANCELLED'}
        rigs = [obj for obj in root.all_objects if obj.type=='ARMATURE' and 'Control_Rig' not in obj.name and not obj.get('_sr_external_preview_rig')]
        if len(rigs)!=1:
            self.report({'ERROR'}, 'This model needs one deform armature for animation export.')
            return {'CANCELLED'}
        armature = rigs[0]
        self.target_collection = root.name
        self.target_uid=str(root.session_uid)
        actions = get_actions(root)
        if not actions:
            self.report({"ERROR"}, "No actions found in the selected armature")
            return {"CANCELLED"}

        # Get the first valid action
        current = armature.animation_data.action if armature.animation_data else None
        first_action = current.name if current and current.name in actions else next((act for act in actions if act != "None"), None)
        if first_action is None:
            self.report({"ERROR"}, "No valid actions found in the selected armature")
            return {"CANCELLED"}
        self.action = first_action
        self.filepath = bpy.path.ensure_ext(self.action, ".ska")

        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.label(text='Animation')
        layout.prop(self, "action", text='')
        header, body = layout.panel('sr_ska_export_debug', default_closed=True)
        header.label(text='Debug Export')
        if body:body.prop(self, "export_tangents")

    def execute(self, context):
        from .utilities.artist_context import find_model
        if self.target_uid:
            from .blender.export_validation import target_model
            try:root=target_model(context,'DRS',self.target_uid)
            except ValueError as exc:
                self.report({'ERROR'},str(exc));return {'CANCELLED'}
        else:root = bpy.data.collections.get(self.target_collection) if self.target_collection else find_model(context,kind='DRS')
        rigs = [obj for obj in root.all_objects if obj.type=='ARMATURE' and 'Control_Rig' not in obj.name and not obj.get('_sr_external_preview_rig')] if root else []
        if len(rigs)!=1:
            self.report({'ERROR'}, 'The original model needs one deform armature. Select it and reopen export.')
            return {'CANCELLED'}
        try:export_ska(context, self.filepath, self.action, export_tangents=self.export_tangents, armature=rigs[0])
        except (ValueError, OSError) as exc:
            self.report({'ERROR'}, str(exc));return {'CANCELLED'}
        return {"FINISHED"}


class NewBFScene(bpy.types.Operator):
    """Create a new Battleforge scene with selectable type and collision support"""

    bl_idname = "scene.new_bf_scene"
    bl_label = "Set Up Skylords Model"
    bl_description = "Create model folders and GameOrientation in this scene; optionally include selected meshes without moving them"
    bl_options = {"REGISTER", "UNDO"}

    scene_type: EnumProperty(  # type: ignore
        name="Scene Type",
        description="Select the type of scene to create",
        items=[
            ("object", "Static Object", "Create a static object scene"),
            ("animated_object", "Animated Object", "Create folders for an animated object; add its rig and animations separately"),
            ("unit", "Unit", "Create folders for a unit; add its rig and animations separately"),
        ],
        default="object",
    )

    collision_support: BoolProperty(  # type: ignore
        name="Collision Support",
        description="Include collision shape collections",
        default=False,
    )
    model_name: StringProperty(name="Model Name",default="object_custom",
        description="Name used for the model collection and suggested export filename")
    use_selected: BoolProperty(name="Include Selected Meshes",default=True,
        description="Move selected meshes into this model and parent them to GameOrientation while keeping their visible position")

    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self,width=380)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "scene_type")
        layout.prop(self, "model_name")
        layout.prop(self, "use_selected")
        layout.prop(self, "collision_support")

    def execute(self, context):
        import re
        name=re.sub(r'[^a-zA-Z0-9_]+','_',self.model_name.strip()).strip('_')
        if not name:
            self.report({'ERROR'},'Enter a model name');return {'CANCELLED'}
        selected=[o for o in context.selected_objects if o.type=='MESH'] if self.use_selected else []
        for collection in bpy.data.collections:
            if collection.name.startswith('DRSModel_') and any(o.name in collection.all_objects for o in selected):
                self.report({'ERROR'},'These meshes already belong to a model. Select a new mesh or turn off Include Selected Meshes.');return {'CANCELLED'}
        root=create_new_bf_scene(self.scene_type,self.collision_support,name)
        go=next(o for o in root.objects if o.name.startswith('GameOrientation'))
        meshes=next(c for c in root.children if c.name.startswith('Meshes_Collection'))
        for obj in selected:
            world=obj.matrix_world.copy()
            for collection in list(obj.users_collection):collection.objects.unlink(obj)
            meshes.objects.link(obj);obj.parent=go;obj.matrix_world=world
        root['_sr_format']='DRS';root['_sr_model_type']=self.scene_type
        from .utilities.artist_context import find_model
        for branch in context.view_layer.layer_collection.children:
            if branch.collection==root:context.view_layer.active_layer_collection=branch;break
        self.report({"INFO"}, "Model setup created. Select a mesh to create its DRS material.")
        return {"FINISHED"}


class DRS_PT_ModelSetup(bpy.types.Panel):
    bl_label='Model Setup';bl_category='DRS Editor';bl_space_type='VIEW_3D';bl_region_type='UI';bl_order=-100
    def draw(self,context):
        from .utilities.artist_context import find_model
        root=find_model(context)
        if root: self.layout.label(text=root.name.removeprefix('DRSModel_'),icon='OUTLINER_COLLECTION')
        self.layout.operator('scene.new_bf_scene',text='Set Up Model',icon='ADD')
        if root:
            if root.get('_sr_format','DRS')=='DRS' and 'sr_impex_meshgrid_blob' not in root:
                row=self.layout.row();row.enabled=bool(model_size.find_game_orientation(root))
                row.prop(root,'sr_model_size')
            model_check.draw_report(self.layout,context,root)


class ShowMessagesOperator(bpy.types.Operator):
    """Display collected messages in a popup dialog."""

    bl_idname = "my_category.show_messages"
    bl_label = "Messages"
    bl_options = {"REGISTER", "INTERNAL"}

    messages: StringProperty()  # type: ignore

    def execute(self, context):
        # Optional actions upon confirmation
        return {"FINISHED"}

    def invoke(self, context, event):
        width = 800
        return context.window_manager.invoke_popup(self, width=width)

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        for message in self.messages.split("\n"):
            col.label(text=message)


def menu_func_import(self, _context):
    self.layout.operator(
        ImportBFModel.bl_idname,
        text="Battleforge Model (.drs/.bmg) - "
        + (IS_DEV_VERSION and "DEV" or "")
        + " v"
        + str(bl_info["version"][0])
        + "."
        + str(bl_info["version"][1])
        + "."
        + str(bl_info["version"][2]),
    )
    self.layout.operator(
        NewBFScene.bl_idname,
        text="Set Up Skylords Model - "
        + (IS_DEV_VERSION and "DEV" or "")
        + " v"
        + str(bl_info["version"][0])
        + "."
        + str(bl_info["version"][1])
        + "."
        + str(bl_info["version"][2]),
    )


def menu_func_export(self, _context):
    self.layout.operator(ExportDRSModel.bl_idname,text='BattleForge Model (.drs)')
    self.layout.operator(ExportBMGModel.bl_idname,text='BattleForge Building (.bmg)')
    self.layout.operator(ExportSKAFile.bl_idname,text='BattleForge Animation (.ska)')
    self.layout.operator('sr_bms.save',text='BattleForge Mesh States (.bms)')
    self.layout.operator('export_scene.sr_pak',text='BattleForge Package (.pak)')


def register():
    addon_updater_ops.register(bl_info)
    bpy.utils.register_class(ImportBFModel)
    bpy.utils.register_class(ExportDRSModel)
    bpy.utils.register_class(ExportBMGModel)
    pak_export.register()
    bpy.utils.register_class(ExportSKAFile)
    bpy.utils.register_class(NewBFScene)
    model_check.register()
    model_size.register()
    external_resources.register()
    bpy.utils.register_class(DRS_PT_ModelSetup)
    bpy.utils.register_class(ShowMessagesOperator)
    _attach_menus_idempotent()
    bpy.utils.register_class(MyAddonPreferences)
    asset_preferences.register()
    bpy.utils.register_class(DRS_OT_debug_obb_tree)
    register_obb_debug_properties()
    locator_editor.register()
    material_flow_editor.register()
    material_editor.register()
    battleforge_preview.register()
    animation_set_editor.register()
    effect_set_editor.register()
    bmg_state_editor.register()
    building_editor.register()
    ska_editor.register()
    bms_editor.register()
    environment_cubemap_editor.register()


def unregister():
    asset_preferences.unregister()
    addon_updater_ops.unregister()
    bpy.utils.unregister_class(ImportBFModel)
    bpy.utils.unregister_class(ExportDRSModel)
    bpy.utils.unregister_class(ExportBMGModel)
    pak_export.unregister()
    bpy.utils.unregister_class(ExportSKAFile)
    bpy.utils.unregister_class(NewBFScene)
    bpy.utils.unregister_class(DRS_PT_ModelSetup)
    model_check.unregister()
    model_size.unregister()
    external_resources.unregister()
    bpy.utils.unregister_class(ShowMessagesOperator)
    _detach_menus_safely()
    bpy.utils.unregister_class(MyAddonPreferences)
    bpy.utils.unregister_class(DRS_OT_debug_obb_tree)
    unregister_obb_debug_properties()
    locator_editor.unregister()
    battleforge_preview.unregister()
    material_editor.unregister()
    material_flow_editor.unregister()
    animation_set_editor.unregister()
    effect_set_editor.unregister()
    bms_editor.unregister()
    ska_editor.unregister()
    building_editor.unregister()
    bmg_state_editor.unregister()
    environment_cubemap_editor.unregister()
