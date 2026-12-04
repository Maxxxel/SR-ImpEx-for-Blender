"""Export the selected DRS/BMG and its resource package as a native PAK."""
from pathlib import Path, PurePosixPath
import tempfile
import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper
from sr_impex.utilities.asset_package import DEPENDENCY_ITEMS, game_path
from sr_impex.utilities.effect_assets import Asset
from sr_impex.utilities.pak import package_members, pak_path, write_pak


def model_kind(root):
    return 'BMG' if 'sr_impex_meshgrid_blob' in root else 'DRS'


def default_filename(root):
    source=root.get('_bmg_source_path','')
    name=Path(source).stem if source else root.name.removeprefix('DRSModel_')
    return name+('.bmg' if model_kind(root)=='BMG' else '.drs')


def default_folder(root):
    source=root.get('_bmg_source_path','')
    if source:
        native=game_path(Asset('',Path(source)))
        if native:return str(PurePosixPath(native).parent)
    name=root.name.removeprefix('DRSModel_')
    category=('buildings' if model_kind(root)=='BMG' else
              'units' if root.get('_sr_model_type')=='unit' or root.get('_sr_animation_profile')=='UNIT' else 'objects')
    return f'bf1/gfx/{category}/custom/{name}'


def export_package(context,filepath,root,pak_folder,dependency_mode='CUSTOM',include_animations=True,
                   model_filename=''):
    from .asset_preferences import paths
    from .export_validation import refresh_report
    from sr_impex.utilities.artist_context import suggest_drs_export_type
    from sr_impex.utilities.building_export import export_building
    from sr_impex.utilities.drs_utility import save_drs
    destination=Path(filepath).with_suffix('.pak').resolve()
    folder=pak_path(pak_folder.strip().rstrip('/\\'))
    if not folder.startswith('bf1/'):raise ValueError('Folder in PAK must start with bf1/')
    if Path(folder).suffix.lower() in ('.drs','.bmg','.bms','.pak'):
        raise ValueError('Enter the folder in PAK without the model filename')
    game,_=paths(context)
    game_roots=[Path(game).resolve()] if game else []
    game_roots.extend(parent for parent in destination.parents
        if (parent/'base/pak').is_dir() and
        ((parent/'foundationr.dll').is_file() or (parent/'foundation.dll').is_file()))
    if any(destination.is_relative_to(game_root) for game_root in game_roots):
        raise ValueError('Choose an export folder outside your game installation')
    building=model_kind(root)=='BMG'
    filename=model_filename.strip() or default_filename(root)
    if any(c in filename for c in ('/','\\',':','\x00')) or filename in ('.','..'):
        raise ValueError('Model Filename must be a filename without folders')
    suffix='.bmg' if building else '.drs'
    if Path(filename).suffix and Path(filename).suffix.lower()!=suffix:
        raise ValueError('This model exports as '+suffix)
    filename=Path(filename).stem+suffix
    pak_path(filename)
    layout='AUTO' if building else suggest_drs_export_type(root)
    issues=refresh_report(context,root,model_type=layout,include_skas=include_animations,
                          building=building,filepath=str(destination))
    errors=[issue.message for issue in issues if issue.severity=='ERROR']
    if errors:raise ValueError(errors[0])
    with tempfile.TemporaryDirectory(prefix='sr-pak-export-') as temporary:
        stage=Path(temporary)
        model_name=Path(filename).stem
        options=dict(export_all_ska_actions=include_animations,set_model_name_prefix='keep_existing',
                     split_mesh_by_uv_islands=True,auto_fix_quad_faces=True,flip_normals=False,
                     keep_debug_collections=False,mip_maps='auto',dependency_mode=dependency_mode)
        if building:
            export_building(context,str(stage/filename),root=root,model_type='AUTO',**options)
        else:
            result=save_drs(context,str(stage/filename),source_root=root,model_type=layout,
                            model_name=model_name,show_summary=False,**options)
            if result!={'FINISHED'}:
                raise ValueError('Model export failed. Check Export Check and the SR-ImpEx log.')
        result=write_pak(destination,package_members(stage,folder))
        result['model']=pak_path(folder+'/'+filename)
        return result


class ExportPAK(bpy.types.Operator,ExportHelper):
    bl_idname='export_scene.sr_pak'
    bl_label='Export BattleForge Package'
    bl_description='Export the selected model, states, animations and custom resources in one native PAK file'
    filename_ext='.pak'
    filter_glob:StringProperty(default='*.pak',options={'HIDDEN'})
    target_uid:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    target_kind:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    pak_folder:StringProperty(name='Folder in PAK',
        description='Game folder for this model; imported models fill this automatically',
        default='')
    model_filename:StringProperty(name='Model Filename',
        description='Model filename inside the PAK; the archive itself can have a different name',default='')
    dependency_mode:EnumProperty(name='External Resources',items=DEPENDENCY_ITEMS,default='CUSTOM')
    include_animations:BoolProperty(name='Include Animation Files',default=True,
        description='Include the model clips; keep enabled when sharing new or edited animations')

    def _root(self,context):
        from .export_validation import target_model
        from sr_impex.utilities.artist_context import find_model
        return target_model(context,self.target_kind,self.target_uid) if self.target_uid else find_model(context)

    def invoke(self,context,event):
        root=self._root(context)
        if root is None:
            self.report({'ERROR'},'Select a model or building before exporting.');return {'CANCELLED'}
        self.target_uid=str(root.session_uid);self.target_kind=model_kind(root)
        self.model_filename=default_filename(root)
        self.filepath=Path(self.model_filename).stem+'.pak';self.pak_folder=default_folder(root)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self,context):
        layout=self.layout
        try:root=self._root(context)
        except ValueError as exc:layout.label(text=str(exc),icon='ERROR');return
        if root is None:layout.label(text='Select a model or building.',icon='INFO');return
        layout.prop(self,'model_filename')
        layout.prop(self,'pak_folder')
        layout.prop(self,'dependency_mode')
        if any(o.type=='ARMATURE' for o in root.all_objects) or 'AnimationSetJSON' in root:
            layout.prop(self,'include_animations')

    def execute(self,context):
        try:
            root=self._root(context)
            if root is None:raise ValueError('Select a model or building before exporting.')
            if not self.pak_folder:self.pak_folder=default_folder(root)
            result=export_package(context,self.filepath,root,self.pak_folder,
                                  self.dependency_mode,self.include_animations,self.model_filename)
        except (ValueError,OSError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},f'PAK exported: {result["files"]} files; model {result["model"]}')
        return {'FINISHED'}


def register():bpy.utils.register_class(ExportPAK)
def unregister():bpy.utils.unregister_class(ExportPAK)
