"""On-demand export preflight. Draw only reads its report; no frame callbacks."""
import math
from pathlib import Path,PureWindowsPath
import bpy
from .model_check import Issue,check_model,store_report


def validate_clip(action,scene):
    from .animation_utils import clip_frame_range
    if action is None:raise ValueError('Select an existing animation to export.')
    first,last=clip_frame_range(action)
    fps=float(action.get('original_fps',scene.render.fps/scene.render.fps_base))
    if not all(math.isfinite(v) for v in (first,last,fps)) or last<=first or fps<=0:
        raise ValueError('Set a positive clip length and FPS in Clip Settings.')
    if int(action.get('ska_version',7)) not in (6,7):raise ValueError('Choose SKA 6 or 7 in Clip Settings.')


def target_model(context,kind,uid=''):
    from sr_impex.utilities.artist_context import find_model
    if not uid:return find_model(context,kind=kind)
    for root in context.scene.collection.children_recursive:
        if str(root.session_uid)==uid:
            actual='BMG' if 'sr_impex_meshgrid_blob' in root else root.get('_sr_format','DRS')
            if actual==kind:return root
    raise ValueError('The original model is no longer available. Reopen File → Export.')


def check_export(context,root,model_type=None,include_skas=False,building=False,filepath=None):
    from .editors import animation_set_editor as animation,effect_set_editor as effects
    from sr_impex.blender.model_size import factor
    issues,meshes,triangles=check_model(root,model_type)
    def error(text):issues.append(Issue('ERROR',text))
    if context.mode not in ('OBJECT','POSE'):error('Return to Object Mode before exporting.')
    if filepath and any(p.name.lower()=='unpack' for p in Path(filepath).resolve().parents):
        error('Choose a separate export folder; unpacked source assets are read only.')
    source=root.get('_bmg_source_path')
    if filepath and source and Path(filepath).resolve()==Path(source).resolve():
        error('Export to a copy; the imported model file is read only.')
    scopes=[root,*root.children_recursive] if building else [root]
    legacy_debris=any(c.name.startswith(('Debris_Collection','Destruction_State_')) and
        any(o.type=='MESH' and not o.get('_sr_dependency_source') for o in c.all_objects) for c in root.children_recursive)
    if legacy_debris:issues.append(Issue('WARNING','Legacy debris previews are not tracked. Reimport with this version or edit their DRS through External Resources → Edit Resource Model.'))
    for scope in scopes:
        prefix='' if scope==root else scope.name+': '
        if animation.pending_export_changes(scope):error(prefix+'Save pending changes in Animation Set Editor before exporting.')
        if effects.pending_export_changes(scope):error(prefix+'Save pending changes in Effect Set Editor before exporting.')
    rigs=[o for o in root.all_objects if o.type=='ARMATURE' and 'Control_Rig' not in o.name and not o.get('_sr_bmg_pose_instance') and not o.get('_sr_external_preview_rig')]
    if not building:
        from sr_impex.definitions.enums import InformationIndices
        nodes=InformationIndices.get(model_type,[])
        if model_type not in InformationIndices:error('Choose a supported Model Type in the export settings.')
        if model_type and model_type.startswith('Animated'):
            if len(rigs)!=1:error('This Model Type needs one deform armature. Add its skeleton or choose a static Model Type.')
            elif not rigs[0].data.bones:error('The deform armature has no bones.')
        if 'collisionShape' in nodes:
            collision=next((c for c in root.children if c.name.startswith('CollisionShapes_Collection')),None)
            if collision is None:
                if not root.get('_sr_preserved_collision'):error('This Model Type needs collision shapes. Add them or choose a type without collision.')
            elif not any(c.name.startswith(('Boxes_Collection','Spheres_Collection','Cylinders_Collection')) and
                    any(o.type=='MESH' for o in c.objects) for c in collision.children):
                error('The collision collection is empty. Add a collision shape or choose a type without collision.')
    else:
        try:
            from sr_impex.utilities.building_export import create_grid
            grid=create_grid(root)
            if not any(m.has_mesh_set for m in grid.mesh_modules):error('The building has no populated cells. Add a building state before exporting.')
        except (ValueError,TypeError,KeyError,AttributeError) as exc:error('Building settings: '+str(exc))
    if include_skas or factor(root)!=1.:
        from sr_impex.utilities.helpers import _collect_ska_references
        from sr_impex.utilities import drs_utility as du
        from sr_impex.definitions.ska_definitions import SKA
        library=None;seen=set()
        for scope in scopes:
            try:references=_collect_ska_references(scope)
            except (ValueError,TypeError,KeyError,AttributeError) as exc:
                error('Animation references cannot be read: '+str(exc));continue
            for name,original in references:
                key=(scope.session_uid,name)
                if key in seen:continue
                seen.add(key)
                path=PureWindowsPath(name)
                if path.is_absolute() or path.drive or '..' in path.parts:
                    error(f'{name}: use a relative clip filename without parent-folder traversal.');continue
                try:
                    action_name=du._resolve_action_from_blob_name(scope,name,strict=True)
                    if action_name:
                        validate_clip(bpy.data.actions.get(action_name),context.scene)
                    else:
                        source,library=du.resolve_source_ska(scope,original or name,context,library)
                        SKA().read(str(source))
                except (OSError,ValueError,TypeError,KeyError,AssertionError) as exc:
                    error(f'Animation {name}: {exc}. Load the clip or restore its source file before exporting animation files.')
    return issues,meshes,triangles


def refresh_report(context,root,**options):
    issues,meshes,triangles=check_export(context,root,**options)
    store_report(context,root,issues,meshes,triangles)
    return issues


def draw_report(layout,context,root):
    report=context.window_manager.sr_model_report
    if report.root!=root:return
    import textwrap
    errors=[i for i in report.issues if i.severity=='ERROR']
    review=[i for i in report.issues if i.severity!='ERROR']
    box=layout.box()
    box.label(text=f'Export Check: {len(errors)} errors' if errors else 'Export Check: Ready',icon='ERROR' if errors else 'CHECKMARK')
    def messages(area,items):
        for item in items[:4]:
            for index,line in enumerate(textwrap.wrap(item.message,30)):
                area.label(text=line,icon='DOT' if index==0 else 'NONE')
        if len(items)>4:area.label(text=f'{len(items)-4} more in Check Model.')
    messages(box,errors)
    if review:
        header,body=box.panel('sr_export_review',default_closed=True)
        header.label(text='1 item to review' if len(review)==1 else f'{len(review)} items to review')
        if body:messages(body,review)


def report_errors(operator,context,root):
    report=context.window_manager.sr_model_report
    errors=[row.message for row in report.issues if row.severity=='ERROR'] if report.root==root else []
    if not errors:return False
    operator.report({'ERROR'},errors[0]+(f' ({len(errors)-1} more export checks need attention.)' if len(errors)>1 else ''))
    return True
