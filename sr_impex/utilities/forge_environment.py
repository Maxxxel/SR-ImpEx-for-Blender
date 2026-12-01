"""Read the default BF Forge's lighting inputs; no game files are changed."""
from dataclasses import dataclass
import math
import re
import xml.etree.ElementTree as ET

LIGHTING='bf1/map/lighting/lightsetup_sandbox_01.xml'
FLOOR='bf1/gfx/terrain/terrain_textures/theforge/terrain_textures_theforge_12_col.tga'
PROP='bf1/gfx/objects/scenario_objects/sandbox/object_scenario_crystals_02.drs'


def game_direction(value):
    """Engine Y-up to the same Blender basis used by GameOrientation."""
    x,y,z=value
    return (-z,x,y)


def _number(value):
    # Shipped MinSize is "0.3qqq"; retain its numeric prefix rather than editing XML.
    match=re.match(r'\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)',str(value))
    if not match:raise ValueError('Invalid Forge ray number: '+str(value))
    result=float(match[1])
    if not math.isfinite(result):raise ValueError('Non-finite Forge ray number')
    return result


def _settings(library):
    asset=library.resolve(LIGHTING)
    try:return asset,ET.fromstring(asset.read())
    except ET.ParseError as exc:raise ValueError('Invalid Forge lighting XML: '+str(exc)) from exc


def vector(value):
    result=tuple(float(v.strip()) for v in value.split(','))
    if len(result)!=3 or not all(math.isfinite(v) for v in result):raise ValueError('Invalid Forge light vector')
    return result


@dataclass(frozen=True)
class Lighting:
    direction:tuple
    sun:tuple
    sky:tuple
    ground:tuple
    source:str


def read_lighting(library):
    asset,root=_settings(library)
    node=next((n for n in root.iter() if n.tag.casefold()=='globaldsg'),None)
    if node is None:raise ValueError('Forge lighting has no GlobalDSG')
    direction=vector(node.attrib['directional_direction']);length=math.sqrt(sum(v*v for v in direction))
    if length<1e-8:raise ValueError('Forge sun has no direction')
    # CDspDSG::FromXmlElement (1004cfe0): normalize direction, then multiply
    # directional/sky/ground RGB by intensities x/y/z respectively. Linear HDR.
    intensity=vector(node.get('intensities','1,1,1'))
    colors=[tuple(v*intensity[i] for v in vector(node.attrib[key])) for i,key in enumerate(
        ('directional_color','hemispherical_sky','hemispherical_ground'))]
    if any(v<0 for color in colors for v in color):raise ValueError('Negative Forge light intensity')
    return Lighting(tuple(v/length for v in direction),*colors,str(asset.source))


@dataclass(frozen=True)
class Rays:
    position:tuple
    color:tuple
    intensity:float
    glow:float
    min_size:float
    max_size:float
    ground_distance:float
    screen_distance:tuple
    count:int
    texture:str
    cloud_texture:str
    cloud_distortion:str
    cloud_projection:tuple
    cloud_tiling:float
    cloud_scroll:tuple
    cloud_distortion_scale:float


def read_rays(library):
    _,root=_settings(library)
    group=root.find('lightrays')
    if group is None:raise ValueError('Forge settings have no light rays')
    sun=group.find('Sun');ray=group.find('Ray');positions=group.find('Positions')
    cloud=root.find('./Lighting/CloudShadows')
    if any(n is None for n in (sun,ray,positions,cloud)):raise ValueError('Incomplete Forge ray settings')
    number=lambda node,key:_number(node.attrib[key])
    distances=tuple(number(ray,key) for key in ('MinScreenDistance','FullVisibleStart','FullVisibleEnd','MaxScreenDistance'))
    low,high=number(ray,'MinSize'),number(ray,'MaxSize')
    count=int(number(positions,'RaysPerTile'));ground=number(ray,'GroundDistance');tiling=number(cloud,'tiling')
    position=vector(sun.attrib['Position']);color=tuple(number(sun,'Color_'+c) for c in ('Red','Green','Blue'))
    intensity=number(sun,'Intensity');glow=number(sun,'Glow')
    scroll=tuple(_number(v) for v in cloud.attrib['scrollSpeed'].split(','))
    distortion=_number(cloud.attrib['distortion'].split(',')[0]);projection=vector(cloud.attrib['ProjectionDirection'])
    if (not 0<=low<=high or ground<=0 or tiling<=0 or count<0 or count>4096 or position[1]<=0 or
            not distances[0]<distances[1]<=distances[2]<distances[3] or len(scroll)!=2 or
            intensity<0 or glow<0 or any(v<0 for v in color) or abs(projection[1])<1e-8):
        raise ValueError('Invalid Forge ray range or direction')
    return Rays(position,color,intensity,glow,low,high,ground,distances,count,
        ray.attrib['Texture'],cloud.attrib['texture'],cloud.attrib['distortionTexture'],
        projection,tiling,scroll,distortion)
