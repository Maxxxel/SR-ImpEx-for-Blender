"""On-demand, non-destructive artist checks. Never run from draw/frame handlers."""
import json
import math
from dataclasses import dataclass

import bpy
from bpy.props import CollectionProperty, EnumProperty, IntProperty, PointerProperty, StringProperty

from sr_impex.utilities.artist_context import find_model


@dataclass(frozen=True)
class Issue:
    severity: str
    message: str
    object: object = None


def check_model(root, model_type=None):
    """Inspect authoring data; exporter and Map Editor remain the final checks.

    In particular, UV splits may increase vertex counts at export. No scene
    geometry, materials, modifiers, selection or animation state are modified.
    """
    from sr_impex.blender.editors.material_editor import modern
    issues = []
    def add(severity, message, obj=None):
        issues.append(Issue(severity, message, obj))

    collections = [root, *root.children_recursive]
    is_building = root.get('_sr_format') == 'BMG' or 'sr_impex_meshgrid_blob' in root
    candidates = collections if is_building else list(root.children)
    mesh_collections = [c for c in candidates if c.name.startswith('Meshes_Collection')]
    meshes = {o.name: o for c in mesh_collections for o in c.objects if o.type == 'MESH'}
    if not meshes:
        add('ERROR', 'Put at least one render mesh in the model\'s Meshes_Collection.')
    for collection in mesh_collections:
        for obj in collection.all_objects:
            if obj.type == 'MESH' and obj.name not in meshes:
                add('ERROR', 'Move this mesh directly into Meshes_Collection; nested meshes are not exported.', obj)
    rigs = [o for o in root.all_objects if o.type == 'ARMATURE' and 'Control_Rig' not in o.name and not o.get('_sr_bmg_pose_instance') and not o.get('_sr_external_preview_rig')]
    if len(rigs) > 1:
        add('WARNING', 'Multiple deform rigs: check that each state uses its intended skeleton.')
    if not any(o.name.startswith('GameOrientation') for o in root.all_objects):
        add('WARNING', 'No GameOrientation found. Use Set Up Model when preparing a new model.')

    triangle_count = 0
    for obj in meshes.values():
        mesh = obj.data
        triangle_count += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
        if not mesh.vertices or not mesh.polygons:
            add('ERROR', 'This mesh has no faces to export.', obj)
        if len(mesh.vertices) > 32767:
            add('ERROR', 'Over 32,767 vertices. Reduce geometry or split into separate model resources.', obj)
        if mesh.uv_layers.active is None:
            add('ERROR', 'Add a UV map and unwrap this mesh.', obj)
        if any(not all(math.isfinite(v) for v in vertex.co) for vertex in mesh.vertices):
            add('ERROR', 'Mesh contains invalid coordinates. Repair its geometry.', obj)
        if not all(math.isfinite(v) for row in obj.matrix_world for v in row) or abs(obj.matrix_world.determinant()) < 1e-12:
            add('ERROR', 'Object transform has zero scale or invalid values. Correct its transform.', obj)
        material = obj.active_material
        if material is None:
            add('ERROR', 'Create a material in Material Editor.', obj)
        elif not modern(material):
            old = material.node_tree.nodes if material.use_nodes and material.node_tree else ()
            if any(n.name == 'DRS Shader' or n.name == 'DRS_Engine_Group' for n in old):
                add('WARNING', 'Upgrade this older material in Material Editor.', obj)
            else:
                add('ERROR', 'Set up this material in Material Editor before export.', obj)
        else:
            for texture in material.drs_settings.textures:
                if texture.enabled and texture.image is None:
                    add('WARNING', f'{texture.name}: enabled but no image assigned.', obj)
        used_slots = {p.material_index for p in mesh.polygons}
        if any(index != obj.active_material_index for index in used_slots):
            add('WARNING', 'Export uses the active material for this whole mesh. Separate faces by material.', obj)
        from .editors.material_flow_editor import is_preview_wind_modifier
        from .material_distortion import is_distortion_modifier
        unapplied = [m.name for m in obj.modifiers if m.type != 'ARMATURE'
                     and not is_preview_wind_modifier(m) and not is_distortion_modifier(m)]
        # Wind is a preview modifier, intentionally removed by the export copy.
        if unapplied:
            add('WARNING', 'Apply modeling modifiers on a working copy before export: ' + ', '.join(unapplied), obj)
        rig = next((m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object), None)
        if rig is None and len(rigs) == 1:
            rig = rigs[0]
        if rig and not (model_type or '').startswith('Static'):
            groups = {g.index for g in obj.vertex_groups if g.name in rig.data.bones}
            missing, excessive = 0, 0
            for vertex in mesh.vertices:
                count = sum(g.group in groups and g.weight > 0 for g in vertex.groups)
                missing += count == 0
                excessive += count > 4
            if missing:
                add('ERROR', f'{missing} vertices have no matching bone weights. Weight Paint them before export.', obj)
            if excessive:
                add('WARNING', f'{excessive} vertices use over four bones; export keeps the four strongest weights.', obj)

    for key, label in (('AnimationSetJSON', 'Animation Set'), ('EffectSetJSON', 'Effect Set'),
                       ('CDrwLocatorListJSON', 'Locator Set')):
        raw = root.get(key)
        if raw:
            try:
                blob = json.loads(raw)
                if not isinstance(blob, dict):
                    raise ValueError('Expected a settings object')
            except (TypeError, ValueError):
                add('ERROR', f'{label} settings cannot be read. Reload or save them from its editor.')
                continue
            if key in ('AnimationSetJSON','EffectSetJSON'):
                from sr_impex.utilities.animation_settings_check import check_settings
                for level,message in check_settings(blob,key):add(level,message)
            if key == 'CDrwLocatorListJSON':
                bone_count = len(rigs[0].data.bones) if len(rigs) == 1 else None
                locators = blob.get('locators', [])
                if not isinstance(locators, list):
                    add('ERROR', 'Locator Set settings cannot be read. Save them again in Locator Editor.')
                    continue
                for index, locator in enumerate(locators):
                    if not isinstance(locator, dict):
                        add('ERROR', f'Locator {index + 1}: unreadable settings. Save it again in Locator Editor.')
                        continue
                    parent = locator.get('bone_id', -1)
                    if not isinstance(parent, int) or parent < -2 or (bone_count is not None and parent >= bone_count):
                        add('ERROR', f'Locator {index + 1}: choose an attachment that exists on this model.')
                    elif parent >= 0 and not rigs:
                        add('ERROR', f'Locator {index + 1}: bone attachment requires a skeleton.')
    return issues, len(meshes), triangle_count


def store_report(context, root, issues, meshes, triangles):
    report = context.window_manager.sr_model_report
    report.root = root; report.issues.clear(); report.active = 0
    report.meshes, report.triangles = meshes, triangles
    for issue in issues:
        row = report.issues.add()
        row.severity, row.message, row.target = issue.severity, issue.message, issue.object


class SR_PG_ModelIssue(bpy.types.PropertyGroup):
    severity: EnumProperty(items=[('ERROR', 'Error', ''), ('WARNING', 'Review', '')])
    message: StringProperty()
    target: PointerProperty(type=bpy.types.Object)


class SR_PG_ModelReport(bpy.types.PropertyGroup):
    root: PointerProperty(type=bpy.types.Collection)
    issues: CollectionProperty(type=SR_PG_ModelIssue)
    active: IntProperty(default=0)
    meshes: IntProperty()
    triangles: IntProperty()


class SR_OT_CheckModel(bpy.types.Operator):
    """Check meshes, UVs, materials, weights and saved settings without changing them; rerun after edits"""
    bl_idname = 'drs.check_model'
    bl_label = 'Check Model'

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Return to Object Mode to check the current mesh data')
            return False
        return find_model(context) is not None

    def execute(self, context):
        root = find_model(context)
        from .export_validation import check_export
        from sr_impex.utilities.artist_context import suggest_drs_export_type
        building='sr_impex_meshgrid_blob' in root
        issues, meshes, triangles = check_export(context,root,
            model_type='AUTO' if building else suggest_drs_export_type(root),building=building)
        store_report(context, root, issues, meshes, triangles)
        errors = sum(i.severity == 'ERROR' for i in issues)
        self.report({'WARNING'} if issues else {'INFO'},
                    f'{errors} errors, {len(issues) - errors} to review' if issues else 'Model checks passed')
        return {'FINISHED'}


class SR_OT_SelectModelIssue(bpy.types.Operator):
    """Select the affected object so you can fix the reported issue"""
    bl_idname = 'drs.select_model_issue'
    bl_label = 'Select Object'
    bl_options = {'UNDO'}

    def execute(self, context):
        report = context.window_manager.sr_model_report
        if not 0 <= report.active < len(report.issues):
            return {'CANCELLED'}
        obj = report.issues[report.active].target
        if obj is None or context.view_layer.objects.get(obj.name) is None:
            self.report({'WARNING'}, 'The object is not available in this view layer')
            return {'CANCELLED'}
        for selected in list(context.selected_objects): selected.select_set(False)
        obj.hide_set(False); obj.select_set(True)
        context.view_layer.objects.active = obj
        return {'FINISHED'}


class SR_UL_ModelIssues(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        layout.label(text=(item.target.name + ': ' if item.target else '') + item.message,
                     icon='ERROR' if item.severity == 'ERROR' else 'INFO')


def draw_report(layout, context, root):
    layout.operator('drs.check_model', icon='CHECKMARK')
    report = context.window_manager.sr_model_report
    if report.root != root:
        return
    errors = sum(i.severity == 'ERROR' for i in report.issues)
    layout.label(text=f'Last check: {errors} errors, {len(report.issues) - errors} to review',
                 icon='ERROR' if errors else 'CHECKMARK')
    layout.label(text=f'{report.meshes} meshes · {report.triangles:,} triangles')
    if report.issues:
        layout.template_list('SR_UL_ModelIssues', '', report, 'issues', report, 'active', rows=3)
        if 0 <= report.active < len(report.issues):
            import textwrap
            item = report.issues[report.active]
            width = max(24, int(context.region.width / (7 * context.preferences.system.ui_scale)) - 6) if context.region else 55
            for line in textwrap.wrap(item.message, width): layout.label(text=line)
            if item.target: layout.operator('drs.select_model_issue', icon='RESTRICT_SELECT_OFF')


_CLASSES = (SR_PG_ModelIssue, SR_PG_ModelReport, SR_OT_CheckModel, SR_OT_SelectModelIssue, SR_UL_ModelIssues)


def register():
    for cls in _CLASSES: bpy.utils.register_class(cls)
    bpy.types.WindowManager.sr_model_report = PointerProperty(type=SR_PG_ModelReport)


def unregister():
    del bpy.types.WindowManager.sr_model_report
    for cls in reversed(_CLASSES): bpy.utils.unregister_class(cls)
