"""Artist-owned dependency bindings, destruction XML and resource mesh editing."""
from pathlib import Path
import json,math,tempfile
import bpy
from bpy.props import StringProperty,BoolProperty,IntProperty,FloatProperty,PointerProperty,CollectionProperty,EnumProperty
from sr_impex.utilities.asset_package import AssetPackage,Reference,read_references,digest,game_path,tag_mesh
from sr_impex.utilities.effect_assets import EffectLibrary,Asset,virtual_path
from sr_impex.utilities import destruction_xml as xml


def mesh_signature(obj):
    import numpy as np,hashlib
    h=hashlib.sha256();mesh=obj.data
    for collection,attribute,width,dtype in ((mesh.vertices,'co',3,'float32'),(mesh.loops,'vertex_index',1,'int32')):
        values=np.empty(len(collection)*width,dtype=dtype);collection.foreach_get(attribute,values);h.update(values.tobytes())
    for layer in mesh.uv_layers:
        values=np.empty(len(layer.data)*2,dtype='float32');layer.data.foreach_get('uv',values);h.update(values.tobytes())
    from sr_impex.utilities.building_export import raw_game_matrix
    h.update(str(tuple(round(v,7) for row in raw_game_matrix(obj) for v in row)).encode())
    for material in mesh.materials:
        if material:
            h.update(material.name.encode())
            if hasattr(material,'drs_settings'):
                from .editors.animation_set_editor import _snapshot_editor
                h.update(json.dumps(_snapshot_editor(material.drs_settings),sort_keys=True).encode())
            if material.node_tree:
                for node in material.node_tree.nodes:
                    if node.type=='TEX_IMAGE' and node.image:
                        image=node.image;h.update((image.name+image.filepath+str(image.is_dirty)).encode())
                        path=Path(bpy.path.abspath(image.filepath)) if image.filepath else None
                        if path and path.is_file():
                            stat=path.stat();h.update(f'{stat.st_size}:{stat.st_mtime_ns}'.encode())
    return h.hexdigest()


def remember_imported(root):
    for obj in root.all_objects:
        if obj.type=='MESH' and obj.get('_sr_dependency_source'):
            obj['_sr_dependency_signature']=mesh_signature(obj)


def owner(context):
    from sr_impex.utilities.artist_context import find_model
    root=find_model(context)
    return (root.sr_dependency_owner or root) if root else None


def library(context,root=None):
    from .asset_resolution import library as resolve_library
    root=root or owner(context)
    result=resolve_library(context,root.get('_bmg_source_path','') if root else None)
    result.refresh()
    return result


def records(root):
    from sr_impex.utilities.resource_container import restore
    return [{'key':r.key,'reference':r.reference,'source':bpy.path.abspath(r.source),'baseline':r.baseline,
        'install_path':r.install_path,'include':r.include or r.source!=r.original_source or bool(r.content) or bool(r.binary_content) or bool(r.mesh_model),
        'unchanged':r.source==r.original_source and _source_stamp(bpy.path.abspath(r.source))==r.source_stamp and not (r.content or r.binary_content or r.mesh_model or r.include),
        **({'data':r.content.encode('utf8')} if r.content else {'data':restore(r.binary_content)} if r.binary_content else {})} for r in root.sr_external_resources]


def prepare_overrides(context,root,stage,options=None):
    """Rebuild explicitly owned resources; source containers and FX files stay intact."""
    from .editors.bms_editor import capture_package,build_model
    drafts={}
    for scene in bpy.data.scenes:
        if hasattr(scene,'sr_bms') and scene.sr_bms.package_owner==root:
            settings=scene.sr_bms;data=build_model(settings).to_bytes();key=settings.package_key
            if key in drafts and drafts[key]!=data:raise ValueError('This module has different BMS edits in multiple scenes. Keep one BMS draft before exporting.')
            drafts[key]=data;capture_package(settings)
    result=records(root);options=options or {}
    from sr_impex.utilities.building_export import export_resource
    for row,record in zip(root.sr_external_resources,result):
        if row.mesh_model:
            from .export_validation import check_export
            from sr_impex.utilities.artist_context import suggest_drs_export_type
            issues,_,_=check_export(context,row.mesh_model,model_type=suggest_drs_export_type(row.mesh_model))
            errors=[i.message for i in issues if i.severity=='ERROR']
            if errors:raise ValueError(f'{row.name}: {errors[0]}')
            local=Path(stage)/'_owned'/str(row.mesh_model.session_uid)/(Path(row.source).name or 'resource.drs')
            local.parent.mkdir(parents=True,exist_ok=True)
            from sr_impex.utilities.drs_utility import _save_drs_content
            status=_save_drs_content(context,str(local),options.get('split_mesh_by_uv_islands',True),
                options.get('flip_normals',False),False,suggest_drs_export_type(row.mesh_model),local.stem,
                True,'keep_existing',options.get('auto_fix_quad_faces',True),True,options.get('mip_maps','auto'),row.mesh_model)
            if status!={'FINISHED'}:raise ValueError(f'{row.name}: the edited resource could not be exported; check its settings.')
            record['data']=local.read_bytes();record['generated_directory']=str(local.parent)
    # Older imports expose debris meshes directly. Track their source identity
    # so editing those meshes also replaces the correct external DRS.
    groups={}
    for obj in root.all_objects:
        source=obj.get('_sr_dependency_source')
        if source and obj.type=='MESH':groups.setdefault((source,obj.get('_sr_dependency_instance','')),[]).append(obj)
    rebuilt={}
    for (source,instance),objects in groups.items():
        if not any(mesh_signature(o)!=o.get('_sr_dependency_signature') for o in objects):continue
        if any(r.mesh_model and Path(bpy.path.abspath(r.source)).resolve()==Path(source).resolve() for r in root.sr_external_resources):continue
        if any(o.get('_sr_module_preview') for o in objects):
            raise ValueError(f'{Path(source).name}: locator module previews are for placement. Use External Resources → Edit Resource Model for geometry or animation edits.')
        from sr_impex.utilities.building_export import persist_resource
        container=bpy.data.collections.new('__SR_OWNED_RESOURCE__');meshes=bpy.data.collections.new('Meshes_Collection_owned');container.children.link(meshes)
        try:
            for obj in objects:meshes.objects.link(obj)
            persist_resource(container,source)
            local=Path(stage)/'imported'/str(container.session_uid)/Path(source).name;local.parent.mkdir(parents=True,exist_ok=True)
            export_resource(container,container,local,options);raw=local.read_bytes()
            key=game_path(Asset(Path(source).name,Path(source)),Path(source).name)
            if source in rebuilt and rebuilt[source]!=raw:raise ValueError(f'{Path(source).name}: differently edited instances share this resource. Give them separate resource files.')
            rebuilt[source]=raw
            result=[r for r in result if virtual_path(r['key'])!=virtual_path(key)]
            result.append({'key':key,'source':source,'data':raw,'include':True,'generated_directory':str(local.parent)})
        finally:
            bpy.data.collections.remove(meshes);bpy.data.collections.remove(container)
    return result


def _register(root,record):
    row=next((r for r in root.sr_external_resources if virtual_path(r.key)==virtual_path(record['key'])),None)
    if row:
        row.output=record.get('output',row.output);row.stock=record.get('stock',row.stock);return row
    row=root.sr_external_resources.add();row.key=record['key'];row.name=Path(record['reference'].replace('\\','/')).name
    row.reference=record['reference'];row.source=row.original_source=record['source']
    row.baseline=record['baseline'];row.install_path=record.get('install_path','');row.role=record.get('role','RESOURCE')
    row.output=record.get('output','');row.stock=record.get('stock',False)
    row.source_stamp=_source_stamp(row.source)
    return row


def _source_stamp(source):
    try:
        stat=Path(source).stat();return f'{stat.st_size}:{stat.st_mtime_ns}'
    except OSError:return 'missing'


def package_resources(context,root,stage,outputs,mode='CUSTOM',options=None,name=None):
    with tempfile.TemporaryDirectory(prefix='sr-owned-resources-') as working:
        bindings=prepare_overrides(context,root,working,options) if mode!='NONE' else []
        graph=AssetPackage(stage,library(context,root),mode,bindings,include_skas=(options or {}).get('export_all_ska_actions',True))
        for filename,source in outputs:graph.add(filename,source or str(Path(stage)/filename))
        return graph.finish(name or Path(outputs[0][0]).stem)


class ResourceLibrary:
    """Overlay owned working copies for previews, with original relative context."""
    def __init__(self,base,context,root):
        root=root.sr_dependency_owner or root
        self.source_context=Path(root.get('_bmg_source_path','')) if root.get('_bmg_source_path') else None
        self.base=base.with_source(self.source_context) if hasattr(base,'with_source') else base
        self.contexts={}
        self.cache=Path(bpy.utils.user_resource('DATAFILES',path=f'sr_impex/owned_resources/{root.session_uid}',create=True))
        self.bindings={virtual_path(r['key']):r for r in prepare_overrides(context,root,self.cache)}
    def __getattr__(self,name):return getattr(self.base,name)
    def resolve(self,name,relative_to=None):
        relative_to=relative_to or self.source_context
        source=self.contexts.get(str(relative_to.source),relative_to) if isinstance(relative_to,Asset) else relative_to
        hint=self.bindings.get(virtual_path(name))
        try:asset=self.base.resolve(name,source)
        except FileNotFoundError:
            if not hint:raise
            asset=Asset(name,Path(hint['source']))
        key=game_path(asset,asset.name)
        record=self.bindings.get(virtual_path(key)) or hint
        if not record:return asset
        if record.get('generated_directory'):
            result=Asset(asset.name,Path(record['generated_directory'])/Path(asset.source).name)
            self.contexts[str(result.source)]=Asset(asset.name,result.source)
            return result
        working=Asset(game_path(asset,asset.name),Path(record['source'])) if record.get('source') else asset
        if 'data' not in record:return working
        raw=record['data'];path=self.cache/digest(raw)/Path(asset.name).name
        if not path.is_file():path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        result=Asset(asset.name,path);self.contexts[str(path)]=working
        return result


def discover(context,root):
    from sr_impex.utilities.building_export import original_bytes,create_grid
    source=root.get('_bmg_source_path','')
    if not source:raise ValueError('Import a model first, or add an external resource explicitly.')
    raw=original_bytes(root)
    extra=[]
    if 'sr_impex_meshgrid_blob' in root:
        from sr_impex.utilities.asset_package import references
        extra.extend(references(create_grid(root)))
    from .editors.effect_set_editor import blob_to_effectset,EFFECT_BLOB_KEY
    from .editors.locator_editor import blob_to_cdrw,BLOB_KEY
    from sr_impex.utilities.asset_package import references
    for key,reader in ((EFFECT_BLOB_KEY,blob_to_effectset),(BLOB_KEY,blob_to_cdrw)):
        if root.get(key):extra.extend(references(reader(json.loads(root[key]))))
    with tempfile.TemporaryDirectory(prefix='sr-resource-scan-') as directory:
        name=Path(source).name;path=Path(directory)/name;path.write_bytes(raw)
        graph=AssetPackage(directory,library(context,root),overrides=records(root),write=False)
        graph.add(name,source,extra)
        for record in graph.records:_register(root,record)
        root.sr_resource_status=f'{len(root.sr_external_resources)} resources; {len(graph.missing)} references not found locally.'
    return graph


def ensure_reference(context,root,reference):
    existing=next((r for r in root.sr_external_resources if r.reference==reference or r.key==reference),None)
    if existing:return existing
    source=root.get('_bmg_source_path','');asset=library(context,root).resolve(reference,Path(source) if source else None)
    return _register(root,{'key':game_path(asset,reference),'reference':reference,'source':str(asset.source),
        'baseline':digest(asset.read()),'install_path':game_path(asset),'role':'RESOURCE'})


class ResourceBinding(bpy.types.PropertyGroup):
    key:StringProperty(options={'HIDDEN'})
    reference:StringProperty(options={'HIDDEN'})
    source:StringProperty(name='Source File',subtype='FILE_PATH',description='Use a working copy or a new custom resource; the game original is never modified')
    original_source:StringProperty(options={'HIDDEN'})
    baseline:StringProperty(options={'HIDDEN'})
    install_path:StringProperty(name='Game Path',description='Game-relative destination for a global dependency, beginning with bf1; keep the resource filename used by the model')
    include:BoolProperty(name='Include Original',default=False,description='Also package this unchanged global resource; edited and custom files are included automatically')
    content:StringProperty(options={'HIDDEN'})
    binary_content:StringProperty(options={'HIDDEN'})
    mesh_model:PointerProperty(type=bpy.types.Collection)
    role:StringProperty(options={'HIDDEN'})
    output:StringProperty(options={'HIDDEN'})
    stock:BoolProperty(default=False,options={'HIDDEN'})
    source_stamp:StringProperty(options={'HIDDEN'})


class ResourceXmlNode(bpy.types.PropertyGroup):
    path:StringProperty()
    advanced:BoolProperty(default=False)


class ResourceXmlAttribute(bpy.types.PropertyGroup):
    original:StringProperty()
    text:StringProperty(name='Value')
    number:FloatProperty(name='Value',precision=6,description='Native XML scalar value; curve key time is normalized to the curve duration')
    seconds:FloatProperty(name='Duration (s)',min=.000001,precision=6,description='Duration of the effect or selected curve in seconds')
    mode:EnumProperty(name='Addressing',items=[('Clamp','Clamp','Hold the endpoints'),('Loop','Loop','Repeat the curve'),('Bounce','Bounce','Play forward and backward')])
    boolean:BoolProperty(name='Enabled')
    kind:StringProperty()
    def value(self):
        if self.kind=='BOOL':return self.original if self.boolean==(self.original=='1') else ('1' if self.boolean else '0')
        if self.kind=='MODE':return self.mode
        if self.kind in ('NUMBER','DURATION'):
            old=float(self.original)
            value=self.seconds if self.kind=='DURATION' else self.number
            return self.original if math.isclose(value,old,rel_tol=1e-6,abs_tol=1e-8) else format(value,'.9g')
        return self.text


def _xml_selected(state,context):
    if state.loading or not state.raw or not 0<=state.active<len(state.nodes):return
    if state.loaded_path and state.attributes:
        try:state.raw=xml.update(state.raw.encode('utf8'),tuple(json.loads(state.loaded_path)),{r.name:r.value() for r in state.attributes}).decode('utf8')
        except ValueError as exc:
            state.error=str(exc);state.loading=True
            state.active=next(i for i,n in enumerate(state.nodes) if n.path==state.loaded_path)
            state.loading=False;return
    state.error='';state.loaded_path=state.nodes[state.active].path
    root=xml.parse(state.raw.encode('utf8'));node=xml.node_at(root,tuple(json.loads(state.nodes[state.active].path)))
    state.attributes.clear()
    for name,value in node.attrib.items():
        row=state.attributes.add();row.name=name;row.original=row.text=value;row.kind='TEXT'
        if node.tag=='Link' and name in ('world','floor','node','aim','span','locator') and value in ('0','1'):
            row.kind='BOOL';row.boolean=value=='1'
        elif name=='mode' and value in ('Clamp','Loop','Bounce'):row.kind='MODE';row.mode=value
        elif name in ('length','index','value','value1','value2','value3','value4'):
            try:
                number=float(value)
                if math.isfinite(number):
                    row.kind='DURATION' if name=='length' else 'NUMBER';row.number=number;row.seconds=number
            except ValueError:pass


def _xml_load(state,raw):
    root=xml.parse(raw);state.loading=True;state.loaded_path='';state.attributes.clear();state.raw=raw.decode('utf8');state.nodes.clear()
    for path,node in xml.nodes(root):
        row=state.nodes.add();row.path=json.dumps(path);row.name=xml.label(node)
        row.advanced=node.tag=='Link' or node.tag=='Static' and node.get('type')!='Priority'
        row.advanced=row.advanced or any(xml.node_at(root,path[:i]).tag=='Track' and xml.node_at(root,path[:i]).get('type') not in ('Ground Level','Alpha') for i in range(1,len(path)+1))
    state.active=0;state.loading=False;_xml_selected(state,bpy.context)


def _xml_current(state):
    path=tuple(json.loads(state.nodes[state.active].path))
    return xml.update(state.raw.encode('utf8'),path,{r.name:r.value() for r in state.attributes})


def _advanced_xml_changed(state,context):
    if not state.advanced and 0<=state.active<len(state.nodes) and state.nodes[state.active].advanced:state.active=0


class ResourceXmlState(bpy.types.PropertyGroup):
    root:PointerProperty(type=bpy.types.Collection)
    key:StringProperty()
    raw:StringProperty()
    nodes:CollectionProperty(type=ResourceXmlNode)
    active:IntProperty(default=0,update=_xml_selected)
    attributes:CollectionProperty(type=ResourceXmlAttribute)
    advanced:BoolProperty(name='Advanced Fields',default=False,update=_advanced_xml_changed)
    loaded_path:StringProperty()
    loading:BoolProperty(default=False)
    error:StringProperty()


class SR_UL_ResourceXmlNodes(bpy.types.UIList):
    def filter_items(self,context,data,property_name):
        return [self.bitflag_filter_item if data.advanced or not row.advanced else 0 for row in data.nodes],[]
    def draw_item(self,context,layout,data,item,icon,active_data,active_property,index):
        depth=len(json.loads(item.path));row=layout.row(align=True)
        if depth:row.separator(factor=min(3,depth)*.6)
        row.label(text=item.name)


class SR_OT_FindResources(bpy.types.Operator):
    bl_idname='drs.find_external_resources';bl_label='Find Resources'
    bl_description='Find model, debris, destruction XML, texture, effect and sound dependencies; runs only when requested'
    def execute(self,context):
        root=owner(context)
        if root is None:return {'CANCELLED'}
        try:discover(context,root)
        except (ValueError,OSError,AssertionError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},root.sr_resource_status);return {'FINISHED'}


class SR_OT_AddResource(bpy.types.Operator):
    bl_idname='drs.add_external_resource';bl_label='Add Custom Resource';bl_options={'UNDO'}
    bl_description='Bind a new file to a resource name already used by a locator, effect or building state'
    reference:StringProperty(name='Referenced Filename',description='Filename used in the Locator, Effect Set or Building State settings')
    source:StringProperty(name='Working File',subtype='FILE_PATH')
    def invoke(self,context,event):return context.window_manager.invoke_props_dialog(self,width=480)
    def draw(self,context):self.layout.prop(self,'reference');self.layout.prop(self,'source')
    def execute(self,context):
        root=owner(context)
        try:
            if root is None:raise ValueError('Select a model first.')
            virtual_path(self.reference);source=Path(bpy.path.abspath(self.source))
            if not source.is_file():raise ValueError('Choose an existing working file.')
            row=_register(root,{'key':self.reference,'reference':self.reference,'source':str(source),'baseline':digest(source.read_bytes()),'role':'CUSTOM'})
            row.include=True;root.sr_external_active=list(root.sr_external_resources).index(row)
        except (ValueError,OSError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class SR_UL_ExternalResources(bpy.types.UIList):
    def filter_items(self,context,data,property_name):
        flags=[]
        for item in getattr(data,property_name):
            suffix=Path(item.name).suffix.lower();category=data.sr_external_filter
            visible=(category=='ALL' or category=='MODELS' and suffix in ('.drs','.bms','.module','.xml') or
                category=='FX' and suffix in ('.xml','.fxb') or category=='TEXTURES' and suffix in ('.dds','.png','.tga') or
                category=='AUDIO' and suffix in ('.snr','.sns','.wav','.ogg'))
            flags.append(self.bitflag_filter_item if visible and self.filter_name.casefold() in item.name.casefold() else 0)
        return flags,[]
    def draw_item(self,context,layout,data,item,icon,active_data,active_property,index):
        changed=bool(item.content or item.binary_content or item.mesh_model or item.source!=item.original_source or item.include)
        layout.label(text=item.name,icon='TEXT' if item.name.lower().endswith('.xml') else 'FILE_3D' if item.name.lower().endswith(('.drs','.bms')) else 'FILE')
        if changed:layout.label(text='',icon='GREASEPENCIL')


class SR_OT_EditResourceModel(bpy.types.Operator):
    bl_idname='drs.edit_resource_model';bl_label='Edit Resource Model';bl_options={'UNDO'}
    bl_description='Import this DRS as an editable model; its changes are included with its owning model on export'
    def execute(self,context):
        root=owner(context)
        if root is None or not 0<=root.sr_external_active<len(root.sr_external_resources):return {'CANCELLED'}
        row=root.sr_external_resources[root.sr_external_active]
        try:
            if not row.source.lower().endswith('.drs'):raise ValueError('Choose a DRS resource.')
            if not row.mesh_model:
                from sr_impex.utilities.drs_utility import load_drs
                before=set(bpy.data.collections)
                load_drs(context,bpy.path.abspath(row.source),import_animation=False,import_modules=False,import_collision_shape=True)
                row.mesh_model=next(c for c in bpy.data.collections if c not in before and c.name.startswith('DRSModel_'))
                row.mesh_model.sr_dependency_owner=root
            meshes=[o for c in row.mesh_model.children if c.name.startswith('Meshes_Collection') for o in c.all_objects if o.type=='MESH']
            for obj in context.selected_objects:obj.select_set(False)
            for obj in meshes:obj.hide_set(False);obj.select_set(True)
            if meshes:context.view_layer.objects.active=meshes[0]
        except (OSError,ValueError,StopIteration) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class SR_OT_EditResourceXml(bpy.types.Operator):
    bl_idname='drs.edit_resource_xml';bl_label='Destruction XML';bl_options={'UNDO'}
    bl_description='Edit destruction duration, debris resources, priorities and curves; changes are stored in the blend file'
    reference:StringProperty(options={'HIDDEN'})
    def invoke(self,context,event):
        root=owner(context)
        try:
            if root is None:raise ValueError('Select a model first.')
            row=ensure_reference(context,root,self.reference) if self.reference else root.sr_external_resources[root.sr_external_active]
            state=context.window_manager.sr_resource_xml;state.root=root;state.key=row.key
            raw=row.content.encode('utf8') if row.content else Path(bpy.path.abspath(row.source)).read_bytes()
            _xml_load(state,raw)
        except (OSError,ValueError,IndexError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self,width=620)
    def draw(self,context):
        st=context.window_manager.sr_resource_xml;layout=self.layout
        layout.template_list('SR_UL_ResourceXmlNodes','destruction_nodes',st,'nodes',st,'active',rows=7)
        row=layout.row(align=True)
        row.operator('drs.resource_xml_row',text='Add Debris',icon='ADD').operation='PIECE'
        row.operator('drs.resource_xml_row',text='Add Key',icon='KEY_HLT').operation='KEY'
        row.operator('drs.resource_xml_row',text='Remove',icon='REMOVE').operation='REMOVE'
        layout.prop(st,'advanced')
        labels={'length':'Duration (s)','index':'Time (0–1)','resource':'Model Filename','name':'Name','value':'Value','type':'Type',
            'parent':'Parent Element','slot':'Attachment Slot','destinationslot':'Destination Slot','world':'World Space','floor':'Ground Attachment'}
        layout.use_property_split=True;layout.use_property_decorate=False
        for attr in st.attributes:
            if not st.advanced and attr.name in ('dim','world','floor','node','aim','span','locator','parent','slot','destinationslot'):continue
            area=layout.row();area.enabled=attr.name!='type'
            field={'NUMBER':'number','DURATION':'seconds','MODE':'mode','BOOL':'boolean'}.get(attr.kind,'text')
            area.prop(attr,field,text=labels.get(attr.name,attr.name))
        if st.error:layout.label(text=st.error,icon='ERROR')
    def execute(self,context):
        st=context.window_manager.sr_resource_xml
        try:
            raw=_xml_current(st);xml.validate(xml.parse(raw),require_resources=True)
            row=next(r for r in st.root.sr_external_resources if r.key==st.key)
            path=Path(bpy.path.abspath(row.source));original=path.read_bytes() if path.is_file() else b''
            row.content='' if raw==original else raw.decode('utf8')
        except (OSError,ValueError,StopIteration) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class SR_OT_EditResourceBms(bpy.types.Operator):
    bl_idname='drs.edit_resource_bms';bl_label='Edit Mesh States';bl_options={'UNDO'}
    bl_description='Open this module in BMS Editor; its state and transition changes are included with the model'
    def execute(self,context):
        root=owner(context)
        if root is None or not 0<=root.sr_external_active<len(root.sr_external_resources):return {'CANCELLED'}
        row=root.sr_external_resources[root.sr_external_active]
        from .editors.bms_editor import load_model
        try:
            path=Path(bpy.path.abspath(row.source))
            if row.binary_content:
                from sr_impex.utilities.resource_container import restore
                raw=restore(row.binary_content)
                folder=Path(bpy.utils.user_resource('DATAFILES',path='sr_impex/owned_bms',create=True))
                path=folder/(digest(raw)+'.bms');path.write_bytes(raw)
            load_model(context.scene.sr_bms,str(path))
            settings=context.scene.sr_bms;settings.source_path=bpy.path.abspath(row.source)
            settings.source_dir=str(Path(settings.source_path).parent)
            settings.package_owner=root;settings.package_key=row.key
            self.report({'INFO'},'Edit this resource in BMG Editor → BMS Editor. Changes are included with the model.')
        except (OSError,ValueError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class SR_OT_ApplyXmlSection(bpy.types.Operator):
    bl_idname='drs.resource_xml_apply';bl_label='Save Section';bl_description='Keep the selected settings before choosing another debris piece or curve'
    def execute(self,context):
        st=context.window_manager.sr_resource_xml
        try:st.raw=_xml_current(st).decode('utf8')
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class SR_OT_XmlRow(bpy.types.Operator):
    bl_idname='drs.resource_xml_row';bl_label='Edit Destruction';bl_options={'UNDO'}
    operation:EnumProperty(items=[('PIECE','Add Debris',''),('KEY','Add Curve Key',''),('REMOVE','Remove','')])
    def execute(self,context):
        st=context.window_manager.sr_resource_xml
        try:
            path=tuple(json.loads(st.nodes[st.active].path));raw=_xml_current(st)
            raw=xml.remove(raw,path) if self.operation=='REMOVE' else xml.add(raw,path,self.operation)
            _xml_load(st,raw)
        except (ValueError,IndexError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


def draw(layout,context):
    root=owner(context)
    if root is None:layout.label(text='Select a model mesh or collection.',icon='INFO');return
    row=layout.row(align=True);row.operator('drs.find_external_resources',text='Refresh' if root.sr_external_resources else 'Find Resources',icon='FILE_REFRESH')
    row.operator('drs.add_external_resource',text='',icon='ADD')
    if root.sr_resource_status:layout.label(text=f'{len(root.sr_external_resources)} linked resources')
    if not root.sr_external_resources:return
    layout.prop(root,'sr_external_filter',text='Show')
    layout.template_list('SR_UL_ExternalResources','',root,'sr_external_resources',root,'sr_external_active',rows=4)
    if not 0<=root.sr_external_active<len(root.sr_external_resources):return
    item=root.sr_external_resources[root.sr_external_active]
    layout.prop(item,'source')
    local=bool(item.output and not item.output.startswith('AdditionalFiles/'))
    changed=bool(item.content or item.binary_content or item.mesh_model or item.source!=item.original_source)
    if item.stock and not local and not changed:layout.prop(item,'include')
    if item.name.lower().endswith('.xml') and item.role!='AUDIO':layout.operator('drs.edit_resource_xml',icon='TEXT')
    if item.name.lower().endswith('.drs'):layout.operator('drs.edit_resource_model',icon='MESH_DATA')
    if item.name.lower().endswith(('.bms','.module')):layout.operator('drs.edit_resource_bms',icon='OUTLINER_COLLECTION')
    if item.content:layout.label(text='XML changes included on export',icon='CHECKMARK')
    if item.mesh_model:layout.label(text='Edited model included on export',icon='CHECKMARK')
    if item.binary_content:layout.label(text='Mesh-state edits included on export',icon='CHECKMARK')
    if not item.stock and not (item.content or item.mesh_model or item.binary_content):layout.label(text='Custom file included on export',icon='CHECKMARK')
    header,body=layout.panel('sr_resource_install_path',default_closed=True);header.label(text='File Reference')
    if body:
        import textwrap
        for line in textwrap.wrap(item.reference,36):body.label(text=line)
        if local:body.label(text='Included with the model')
        else:
            target=body.column();target.enabled=False;target.prop(item,'install_path',text='Destination')


class SR_PT_ExternalResources(bpy.types.Panel):
    bl_label='External Resources';bl_idname='SR_PT_external_resources';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='DRS Editor';bl_options={'DEFAULT_CLOSED'}
    @classmethod
    def poll(cls,context):
        root=owner(context)
        return root is None or 'sr_impex_meshgrid_blob' not in root
    def draw(self,context):draw(self.layout,context)


CLASSES=(ResourceBinding,ResourceXmlNode,ResourceXmlAttribute,ResourceXmlState,SR_UL_ResourceXmlNodes,SR_OT_FindResources,SR_OT_AddResource,
    SR_UL_ExternalResources,SR_OT_EditResourceModel,SR_OT_EditResourceXml,SR_OT_EditResourceBms,SR_OT_ApplyXmlSection,SR_OT_XmlRow,SR_PT_ExternalResources)


def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Collection.sr_external_resources=CollectionProperty(type=ResourceBinding)
    bpy.types.Collection.sr_external_active=IntProperty(default=0)
    bpy.types.Collection.sr_resource_status=StringProperty()
    bpy.types.Collection.sr_dependency_owner=PointerProperty(type=bpy.types.Collection)
    bpy.types.Collection.sr_external_filter=EnumProperty(items=[('MODELS','Models & Destruction',''),('FX','Effects',''),('TEXTURES','Textures',''),('AUDIO','Audio',''),('ALL','All Resources','')],default='MODELS')
    bpy.types.WindowManager.sr_resource_xml=PointerProperty(type=ResourceXmlState)


def unregister():
    del bpy.types.WindowManager.sr_resource_xml
    for name in ('sr_external_resources','sr_external_active','sr_resource_status','sr_dependency_owner','sr_external_filter'):delattr(bpy.types.Collection,name)
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
