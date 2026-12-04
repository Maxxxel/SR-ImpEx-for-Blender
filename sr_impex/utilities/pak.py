"""Native BF PAK v1 writer: raw members and a zlib-compressed directory."""
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import zlib
from .effect_assets import pak_entries
from .export_naming import local_name

UINT32_MAX=0xffffffff
BLOCK_SIZE=1024*1024


def pak_path(name):
    value=local_name(name)
    if '\x00' in value:raise ValueError('PAK member paths cannot contain NUL bytes')
    try:return value.encode('latin1').lower().decode('latin1')
    except UnicodeEncodeError as exc:raise ValueError('PAK paths must use Latin-1 characters: '+value) from exc


def _digest(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for data in iter(lambda:stream.read(BLOCK_SIZE),b''):result.update(data)
    return result.digest()


def package_members(stage,model_folder):
    """Place local model files and AdditionalFiles at their engine paths."""
    from .asset_package import EXTENSIONS
    stage=Path(stage).resolve();prefix=pak_path(model_folder.rstrip('/\\'))
    if not prefix.startswith('bf1/'):raise ValueError('Folder in PAK must start with bf1/')
    members=[]
    for path in sorted(stage.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:continue
        if not path.resolve().is_relative_to(stage):raise ValueError('Package resource is outside the export folder')
        relative=path.relative_to(stage).as_posix()
        if relative.casefold().startswith('additionalfiles/'):
            name=pak_path(relative.split('/',1)[1])
            if not name.startswith('bf1/'):raise ValueError('Additional resource has no bf1/ game path')
        elif relative.casefold().startswith('bf1/'):name=pak_path(relative)
        else:name=prefix+'/'+relative
        members.append((name,path))
    return members


def write_pak(destination,members):
    """Stream an atomic archive and verify every written member before publishing."""
    destination=Path(destination).resolve()
    records={}
    for name,source in members:
        key=pak_path(name);source=Path(source).resolve()
        if source==destination:raise ValueError('A source file cannot also be the output PAK')
        encoded=key.replace('/','\\').encode('latin1')
        if not 0<len(encoded)<=32768:raise ValueError('PAK member path is too long')
        if key in records:
            if _digest(source)!=_digest(records[key][0]):raise ValueError('Two different resources use the same PAK path: '+key)
            continue
        records[key]=(source,encoded,source.stat().st_size)
    if not records:raise ValueError('There are no model resources to package')
    if len(records)>1_000_000:raise ValueError('PAK has too many members')
    directory_size=4+sum(12+len(encoded) for _,encoded,_ in records.values())
    data_size=16+sum(size for _,_,size in records.values())
    if directory_size>128*1024*1024:
        raise ValueError('The PAK resource list is too large. Export fewer external resources.')
    if data_size>UINT32_MAX:
        raise ValueError('PAK v1 is limited to 4 GiB (32-bit offsets). Export fewer external resources.')
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(prefix=destination.name+'.',suffix='.tmp',
                                         dir=destination.parent,delete=False) as output:
            temporary=Path(output.name);output.write(b'\0'*16)
            directory=bytearray(struct.pack('<I',len(records)));digests={}
            for name,(source,encoded,size) in sorted(records.items()):
                start=output.tell();digest=hashlib.sha256()
                with source.open('rb') as stream:
                    for data in iter(lambda:stream.read(BLOCK_SIZE),b''):
                        if output.tell()+len(data)>UINT32_MAX:raise ValueError('PAK v1 is limited to 4 GiB (32-bit offsets). Export fewer external resources.')
                        output.write(data);digest.update(data)
                stop=output.tell()
                if stop-start!=size:raise ValueError('A resource changed size while packaging: '+name)
                directory.extend(struct.pack('<I',len(encoded))+encoded+struct.pack('<II',start,stop))
                digests[name]=digest.digest()
            offset=output.tell();compressed=zlib.compress(directory)
            if offset+len(compressed)>UINT32_MAX:raise ValueError('PAK v1 is limited to 4 GiB (32-bit offsets). Export fewer external resources.')
            output.write(compressed);output.seek(0)
            output.write(struct.pack('<4I',0x014b4150,offset,len(directory),len(compressed)))
        entries=pak_entries(temporary)
        if len(entries)!=len(records):raise ValueError('PAK directory verification failed')
        with temporary.open('rb') as stream:
            for entry in entries:
                stream.seek(entry.offset);remaining=entry.size;digest=hashlib.sha256()
                while remaining:
                    data=stream.read(min(remaining,BLOCK_SIZE))
                    if not data:raise ValueError('PAK member verification failed')
                    digest.update(data);remaining-=len(data)
                if digest.digest()!=digests[pak_path(entry.name)]:raise ValueError('PAK member verification failed: '+entry.name)
        size=temporary.stat().st_size
        os.replace(temporary,destination);temporary=None
        return {'files':len(records),'bytes':size,'path':str(destination)}
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
