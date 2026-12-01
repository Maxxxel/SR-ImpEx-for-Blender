"""One model-relative resource search for imports, previews and export packages."""
from pathlib import Path
import bpy
from sr_impex.utilities.effect_assets import EffectLibrary,package_directory

_libraries={}


def library(context=None,source=None):
    from .asset_preferences import paths
    context=context or bpy.context
    game,effects=paths(context)
    folder=package_directory(source)
    anchor=folder or (Path(source).resolve().parent if source else '')
    key=(game,effects,str(anchor))
    system_key=(game,effects,'')
    if system_key not in _libraries:_libraries[system_key]=EffectLibrary(game,effects,use_paks=False)
    if key not in _libraries:
        _libraries[key]=_libraries[system_key].with_source(source)
    return _libraries[key]


def import_file(directory,name,required=True):
    """Resolve without editing or extracting game originals. Missing optional files log errors."""
    parent=Path(directory)/'__model__.drs'
    try:
        return str(library(source=parent).resolve(name,parent).source)
    except FileNotFoundError as exc:
        if required:raise
        from sr_impex.core.message_logger import MessageLogger
        MessageLogger().log(str(exc),'Missing Resource','ERROR')
        return str(Path(directory)/name)
