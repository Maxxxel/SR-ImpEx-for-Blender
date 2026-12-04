"""Dependency closure and portable asset packages. Original assets are read only.

Local model resources retain their relative layout. Global/custom resources are
placed under AdditionalFiles/<game path>; no reference is silently redirected.
This module is Blender independent so packaging can be checked without a UI.
"""
from dataclasses import dataclass,fields,is_dataclass
from pathlib import Path,PurePosixPath
import hashlib,json
import xml.etree.ElementTree as ET
from .effect_assets import Asset,virtual_path

EXTENSIONS={'.drs','.bmg','.bms','.ska','.fxb','.xml','.dds','.tga','.png','.wav','.ogg','.snr','.sns','.module'}
DEPENDENCY_ITEMS=[('CUSTOM','Local + Custom','Include local modules, destruction XML and debris plus custom or edited global effects and their dependencies'),
    ('ALL','All References','Also include unchanged global effects, textures and sounds; can create a large export'),
    ('NONE','Model Files Only','Skip dependency packaging; external files must already be installed')]


@dataclass(frozen=True)
class Reference:
    name:str
    role:str='RESOURCE'
    folder:str=''


def references(value,seen=None):
    """Typed binary fields, including extensionless audio and FX texture names."""
    seen=set() if seen is None else seen
    if value is None or id(value) in seen:return
    if type(value).__name__=='Texture' and getattr(value,'name',''):
        name=value.name
        yield Reference(name if name.lower().endswith('.dds') else name+'.dds','TEXTURE');return
    if type(value).__name__=='StateTransition':
        if value.file_name:yield Reference(value.file_name,'DESTRUCTION' if value.file_name.lower().endswith('.xml') else 'EFFECT')
        return
    if type(value).__name__=='SMeshState':
        if value.has_files==1:
            if value.drs_file:yield Reference(value.drs_file,'STATE_MODEL')
            if value.uk_file:yield Reference(value.uk_file,'EFFECT')
        return
    if type(value).__name__=='SLocator':
        name=value.file_name
        if name and Path(name).suffix.lower() in EXTENSIONS:
            yield Reference(name,'MODULE' if value.class_id in (1,2) else 'EFFECT' if Path(name).suffix.lower() in ('.fxb','.xml') else 'RESOURCE')
        return
    if type(value).__name__=='Keyframe' and hasattr(value,'keyframe_type'):
        if value.keyframe_type in (0,1,2):
            for variant in value.variants:
                if variant.name:yield Reference(variant.name,'AUDIO' if value.keyframe_type==0 else 'EFFECT')
        return
    if isinstance(value,str):
        if PurePosixPath(value.replace('\\','/')).suffix.lower() in EXTENSIONS:yield Reference(value)
        return
    seen.add(id(value))
    if is_dataclass(value):
        names=dict.fromkeys([f.name for f in fields(value)]+list(vars(value)))
        for name in names:
            child=getattr(value,name)
            if name.endswith('_node') or name.startswith('_') or name in ('parent','name','setup_file_name'):continue
            if type(value).__name__=='FxMaster' and name in ('skeleton_file','animation_file') and not (value.skeleton_file and value.animation_file):continue
            if isinstance(child,str) and child:
                if name=='sound_file':yield Reference(child,'AUDIO');continue
                if name=='animation_file':yield Reference(child,'ANIMATION','meshes');continue
                if name=='skeleton_file':yield Reference(child,'MODEL','meshes');continue
                if name in ('texture_one','texture_two','color_texture','normal_texture','emitter_file','system_file','trail_file'):
                    yield Reference(child if Path(child).suffix else child+'.dds','TEXTURE','textures');continue
                if name in ('physic_file','mesh_file','decal_file','mesh_material_file'):
                    yield Reference(child,'MODEL','meshes');continue
            yield from references(child,seen)
    elif isinstance(value,(list,tuple)):
        for child in value:yield from references(child,seen)


def xml_references(raw):
    try:root=ET.fromstring(raw)
    except ET.ParseError as exc:raise ValueError('Invalid resource XML: '+str(exc)) from exc
    for element in root.iter():
        if element.tag=='Element' and element.get('type')=='PhysicObject' and element.get('resource'):
            yield Reference(element.get('resource'),'DEBRIS','meshes')
        elif element.tag=='Static' and element.get('type')=='SoundFilename' and element.get('value'):
            yield Reference(element.get('value'),'AUDIO')
        else:
            for name in element.attrib.values():
                if PurePosixPath(name.replace('\\','/')).suffix.lower() in EXTENSIONS:yield Reference(name)
        if root.tag=='fxSoundSet' and element.tag=='variant' and (element.text or '').strip():
            yield Reference(element.text.strip(),'AUDIO')


def read_references(name,raw):
    suffix=PurePosixPath(name).suffix.lower()
    if suffix=='.xml':return list(xml_references(raw))
    if suffix in ('.drs','.bmg','.bms','.fxb'):
        if suffix=='.fxb':
            from .effect_inspection import read_effect
            value=read_effect(raw)
        elif suffix=='.drs':
            from sr_impex.definitions.drs_definitions import DRS
            from io import BytesIO
            # DRS.read accepts a path, unlike BMS/BMG; use the resource reader.
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix='sr-dependency-read-') as temp:
                path=Path(temp)/'resource.drs';path.write_bytes(raw);value=DRS().read(str(path))
        else:
            from sr_impex.definitions.bmg_definitions import BMG,BMS
            value=(BMG() if suffix=='.bmg' else BMS()).read_bytes(raw)
        return list(references(value))
    if suffix=='.snr':
        # A streamed cue uses a sibling SNS; an absent SNS can be a RAM-only cue.
        return [Reference(str(PurePosixPath(name).with_suffix('.sns')),'AUDIO_STREAM')]
    return []


def game_path(asset,fallback=''):
    """Use actual BF namespace when present, not an arbitrary filesystem root."""
    for value in (asset.name,asset.source.as_posix()):
        parts=value.replace('\\','/').split('/')
        index=next((i for i,p in enumerate(parts) if p.casefold()=='bf1'),None)
        if index is not None:return '/'.join(parts[index:])
    return fallback


def digest(raw):return hashlib.sha256(raw).hexdigest()


def tag_mesh(obj,source,instance,index):
    obj['_sr_dependency_source']=str(Path(source).resolve())
    obj['_sr_dependency_instance']=instance;obj['_sr_dependency_mesh_index']=index


class AssetPackage:
    def __init__(self,stage,library,mode='CUSTOM',overrides=(),write=True,include_skas=True):
        if mode not in ('NONE','CUSTOM','ALL'):raise ValueError('Unknown dependency export option')
        self.stage=Path(stage).resolve();self.library=library;self.mode=mode;self.write=write
        self.overrides={virtual_path(r['key']):r for r in overrides}
        self.aliases={}
        for record in self.overrides.values():
            alias=virtual_path(record.get('reference',record['key']))
            self.aliases.setdefault(alias,[]).append(record)
        self.records=[];self.missing=[];self._seen=set();self._outputs={};self._used=set()
        self._generated={}
        self.include_skas=include_skas;self.root_outputs=set();self.skipped_animations=[];self.model_folder=''

    def _override(self,ref,asset,key):
        for candidate in (key,ref.name):
            record=self.overrides.get(virtual_path(candidate))
            if record is not None:return record
        aliases=self.aliases.get(virtual_path(ref.name),[])
        if len(aliases)==1:return aliases[0]
        return None

    def _resolve(self,ref,parent):
        name=ref.name.replace('\\','/')
        if name.lower().endswith('.module'):name=name[:-7]+'.bms'
        virtual_path(name) # Reject absolute paths, traversal, drives and NULs.
        generated=self._generated.get(str(parent.source))
        if generated:
            candidate=Path(generated)/name
            if candidate.is_file():return Asset(name,candidate)
        if parent.source.parent.name.casefold()=='meshes' and Path(name).suffix.lower() in ('.dds','.tga','.png'):
            nearby=parent.source.parent.parent/name
            if nearby.is_file():return Asset(name,nearby)
        if ref.role=='AUDIO':
            from .effect_audio import resolve_audio
            return resolve_audio(self.library,name,parent)
        if ref.folder and '/' not in name:
            try:return self.library.resolve(ref.folder+'/'+name,parent)
            except FileNotFoundError:pass
        try:return self.library.resolve(name,parent)
        except ValueError:
            # Building construction locators use the shared construction folder.
            # A matching FX mesh basename must not make that lookup ambiguous.
            if (ref.role=='MODULE' and '/' not in name and
                    game_path(parent,parent.name).casefold().startswith('bf1/gfx/buildings/')):
                try:return self.library.resolve('bf1/gfx/buildings/construction/'+name,parent)
                except FileNotFoundError:pass
            raise

    def _local_output(self,asset,parent,parent_output,ref):
        name=ref.name.replace('\\','/')
        if name.lower().endswith('.module'):name=name[:-7]+'.bms'
        if name.casefold().startswith('bf1/'):return None
        # Canonical global names do not become model-local merely because an
        # asset library could resolve their basename.
        base=parent.source.parent.resolve()
        source=asset.source.resolve()
        if asset.size>=0:return None
        nearby=base/name
        if nearby.resolve()==source:return str(PurePosixPath(parent_output).parent/name)
        if ref.folder and (base/ref.folder/name).resolve()==source:
            return str(PurePosixPath(parent_output).parent/ref.folder/name)
        # DDS names in debris models resolve in the enclosing building folder.
        if base.name.casefold()=='meshes' and (base.parent/name).resolve()==source:
            return str(PurePosixPath(parent_output).parent.parent/name)
        return None

    def _raw(self,asset,override):
        if override:
            if override.get('data') is not None:return override['data']
            if override.get('source'):return Path(override['source']).read_bytes()
        return asset.read()

    def add(self,name,source_path,extra=()):
        """Traverse a generated model, using original source context for lookups."""
        path=self.stage/name
        raw=path.read_bytes()
        parent=Asset(game_path(Asset(name,Path(source_path))) or name,Path(source_path))
        self.root_outputs.add(name)
        if not self.model_folder and game_path(parent):self.model_folder=str(PurePosixPath(game_path(parent)).parent)
        self._walk(parent,name,read_references(name,raw)+list(extra))

    def _walk(self,parent,parent_output,refs,global_context=False):
        if self.mode=='NONE':return
        for ref in refs:
            if not self.include_skas and parent_output in self.root_outputs and Path(ref.name).suffix.lower()=='.ska':
                self.skipped_animations.append({'reference':ref.name,'parent':parent_output});continue
            edge=(str(parent.source).casefold(),parent_output,ref.name,ref.folder)
            if edge in self._seen:continue
            self._seen.add(edge)
            if len(self._seen)>20000:raise ValueError('Dependency graph exceeds 20,000 resources; inspect cyclic or oversized references')
            # A binding with an explicit source also resolves newly created files.
            hint=self.overrides.get(virtual_path(ref.name))
            if hint is None:
                qualified=str(PurePosixPath(game_path(parent,parent.name)).parent/ref.name)
                hint=self.overrides.get(virtual_path(qualified))
            if hint is None and len(self.aliases.get(virtual_path(ref.name),[]))==1:hint=self.aliases[virtual_path(ref.name)][0]
            try:
                asset=self._resolve(ref,parent)
            except (FileNotFoundError,ValueError) as exc:
                if hint and hint.get('source'):
                    name=ref.name[:-7]+'.bms' if ref.name.lower().endswith('.module') else ref.name
                    asset=Asset(name,Path(hint['source']))
                elif (self.stage/PurePosixPath(parent_output).parent/ref.name.replace('\\','/')).is_file():continue
                else:
                    if isinstance(exc,ValueError):raise
                    if ref.role=='AUDIO_STREAM':continue
                    self.missing.append({'reference':ref.name,'parent':parent_output,'reason':str(exc)})
                    if hint or ref.role in ('DEBRIS','MODULE','STATE_MODEL','DESTRUCTION'):
                        raise ValueError(f'Missing required dependency: {ref.name}') from exc
                    continue
            local=self._local_output(asset,parent,parent_output,ref)
            generated=self._generated.get(str(parent.source))
            if generated and asset.source.parent.resolve()==Path(generated).resolve():
                base=PurePosixPath(parent_output).parent
                if parent.source.parent.name.casefold()=='meshes' and ref.role=='TEXTURE':base=base.parent
                local=str(base/ref.name)
            if local is None and hint and not ref.name.lower().startswith('bf1/'):
                suffix=Path(ref.name).suffix.lower()
                if ref.role=='MODULE':local=str(PurePosixPath(parent_output).parent/(ref.name[:-7]+'.bms' if suffix=='.module' else ref.name))
                elif ref.role=='DEBRIS':local=str(PurePosixPath(parent_output).parent/'meshes'/ref.name)
                elif Path(parent_output).suffix.lower() in ('.drs','.bms','.bmg') and suffix in ('.drs','.bms','.ska','.xml') and ref.role!='AUDIO':
                    local=str(PurePosixPath(parent_output).parent/ref.name)
            if global_context:local=None
            canonical=game_path(asset)
            key=canonical or (str(PurePosixPath(parent.name).parent/ref.name) if local else ref.name)
            override=self._override(ref,asset,key)
            if override:self._used.add(virtual_path(override['key']))
            if override and override.get('generated_directory'):self._generated[str(asset.source)]=override['generated_directory']
            if override and override.get('generated_directory') and override.get('source'):self._generated[str(Path(override['source']))]=override['generated_directory']
            stock=bool(self.library.game_root and asset.source.resolve().is_relative_to(self.library.game_root/'Mods'/'Unpack')) or asset.size>=0
            leaf=Path(asset.name).suffix.lower() not in ('.drs','.bmg','.bms','.fxb','.xml')
            # RAM/stream audio and global textures can be enormous. A stock
            # reference needs no bytes until it is copied or fingerprinted.
            skip_bytes=self.write and stock and leaf and self.mode=='CUSTOM' and (not override or override.get('unchanged'))
            raw=b'' if skip_bytes else self._raw(asset,override)
            fingerprint=(override or {}).get('baseline','') if skip_bytes else digest(raw)
            custom=bool(override and (override.get('include',True) or (override.get('baseline') and override.get('baseline')!=fingerprint))) or not stock
            if override and override.get('install_path'):
                canonical=virtual_path(override['install_path'])
                if not canonical.startswith('bf1/'):raise ValueError(f'{ref.name}: use a Game Path beginning with bf1/.')
                if PurePosixPath(canonical).name.casefold()!=PurePosixPath(asset.name.replace('\\','/')).name.casefold():
                    raise ValueError(f'{ref.name}: Game Path must keep the referenced filename. Change the model reference to rename a resource.')
            if not canonical and local is None:
                suffix=Path(ref.name).suffix.lower()
                folder='bf1/sound/ram' if suffix in ('.snr','.sns','.wav','.ogg') or ref.role.startswith('AUDIO') else 'bf1/gfx/effects'
                parent_game=game_path(parent)
                if parent_game and not ref.role.startswith('AUDIO'):
                    folder=str(PurePosixPath(parent_game).parent)
                    if folder.endswith('/meshes') and ref.role=='TEXTURE':folder=str(PurePosixPath(folder).parent)+'/textures'
                leaf=asset.name.replace('\\','/')
                if ref.folder and '/' not in leaf:leaf=ref.folder+'/'+leaf
                elif ref.role=='TEXTURE' and '/' not in leaf and not folder.endswith('/textures'):leaf='textures/'+leaf
                canonical=folder+'/'+leaf
            output=local or 'AdditionalFiles/'+canonical
            virtual_path(output)
            included=local is not None or custom or self.mode=='ALL'
            if included and skip_bytes:raw=self._raw(asset,override);fingerprint=digest(raw)
            staged=self.stage/output
            # Rebuilt meshes/textures already in the stage take precedence over
            # their imported originals; their dependencies still need traversal.
            if local and staged.is_file() and not override:raw=staged.read_bytes();fingerprint=digest(raw)
            identity=(str(asset.source).casefold(),asset.offset,key,fingerprint)
            if identity in self._outputs.get(output,set()):continue
            if output in self._outputs and included:raise ValueError(f'Two different resources need the same export path: {output}')
            self._outputs.setdefault(output,set()).add(identity)
            record={'key':key,'reference':ref.name,'parent':parent_output,'role':ref.role,
                'source':str(asset.source),'baseline':fingerprint,'install_path':canonical or '',
                'output':output if included else '', 'included':included,'stock':stock}
            self.records.append(record)
            if included and self.write:
                staged.parent.mkdir(parents=True,exist_ok=True);staged.write_bytes(raw)
            # Global original effects can refer to custom replacement textures,
            # sounds and meshes. Walk them even if the effect itself is stock.
            next_output=output
            try:children=read_references(asset.name,raw)
            except (ValueError,AssertionError,EOFError) as exc:
                if included and custom:raise ValueError(f'Cannot inspect custom resource {ref.name}: {exc}') from exc
                self.missing.append({'reference':ref.name,'parent':parent_output,'reason':'Dependency parser: '+str(exc)});continue
            child_context=Asset(game_path(asset,asset.name),Path(override['source'])) if override and override.get('source') else asset
            self._walk(child_context,next_output,children,local is None)

    def finish(self,name):
        unused=set(self.overrides)-self._used
        active_unused=[self.overrides[k]['key'] for k in unused if self.overrides[k].get('include',True)]
        manifest={'version':1,'mode':self.mode,'resources':[{k:v for k,v in row.items() if k!='source'} for row in self.records],
            'missing':self.missing,'unused_bindings':active_unused,'animations_not_included':self.skipped_animations,
            'source_model_folder':self.model_folder,'suggested_model_install_folder':str(PurePosixPath(self.model_folder)/name) if self.model_folder else '',
            'files':sorted(p.relative_to(self.stage).as_posix() for p in self.stage.rglob('*') if p.is_file())}
        if self.write:
            (self.stage/(name+'.assets.json')).write_text(json.dumps(manifest,indent=2),encoding='utf8')
        return manifest
