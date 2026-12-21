"""Preserve local resource references and allocate collision-free export names."""
from contextvars import ContextVar
from functools import wraps
from pathlib import Path, PurePosixPath

_CURRENT = ContextVar('sr_export_names', default=None)


def export_path_error(filepath, source=None):
    """Return one actionable message for a protected export destination."""
    destination = Path(filepath).resolve()
    if any(p.name.lower() == 'unpack' for p in destination.parents):
        return 'Choose an export folder outside the unpacked game files. You can keep the filename.'
    if not source:
        return None
    original = Path(source).resolve()
    # Buildings also write state meshes and textures beside the main file.
    if destination.suffix.lower() == '.bmg' and destination.is_relative_to(original.parent):
        return 'Choose a folder outside the original building folder to protect its files. You can keep the filename.'
    if destination == original:
        kind = original.suffix[1:].upper()
        return f'This would overwrite the original {kind}. Choose a different folder. You can keep the filename.'
    return None


def local_name(value):
    value = str(value).replace('\\', '/')
    if not value or value.startswith('/') or ':' in value or any(
            part in ('', '.', '..') for part in value.split('/')):
        raise ValueError(f'Export resource must be a local relative filename: {value}')
    return value


def resource_name(existing, original_model, model, fallback):
    """Keep a source suffix, including Module/decal, when renaming a building."""
    value = local_name(existing or fallback)
    path = PurePosixPath(value)
    filename = path.name
    if original_model and filename.casefold().startswith(original_model.casefold() + '_'):
        filename = model + filename[len(original_model):]
    result = str(path.with_name(filename))
    return result if result.lower().endswith('.drs') else result + '.drs'


class ExportNames:
    def __init__(self):
        self.content = {}
        self.names = {}
        self.conversions = {}

    def texture(self, folder, model, suffix, signature, preferred=None):
        preferred = local_name(preferred) if preferred else None
        folder = str(Path(folder).resolve())
        key = (folder, signature, preferred.casefold() if preferred else None)
        if key in self.content:
            return self.content[key]
        reference = preferred or model + suffix
        reference = local_name(reference)
        path = PurePosixPath(reference)
        extension = '.dds' if path.suffix.lower() == '.dds' else ''
        stem = path.name[:-4] if extension else path.name
        counter = 0
        while True:
            candidate = str(path.with_name(stem + (f'_{counter}' if counter else '') + extension))
            disk = candidate if candidate.lower().endswith('.dds') else candidate + '.dds'
            identity = (folder, disk.casefold())
            owner = self.names.get(identity)
            if owner is None or owner == key:
                self.names[identity] = key
                self.content[key] = candidate
                return candidate
            counter += 1


def names():
    current = _CURRENT.get()
    if current is None:
        current = ExportNames()
        _CURRENT.set(current)
    return current


def isolated_names(function):
    @wraps(function)
    def run(*args, **kwargs):
        token = _CURRENT.set(ExportNames())
        try:
            return function(*args, **kwargs)
        finally:
            _CURRENT.reset(token)
    return run
