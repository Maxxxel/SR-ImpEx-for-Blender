"""Lossless-until-edited XML operations for native destruction resources."""
import math
import xml.etree.ElementTree as ET


def parse(raw):
    parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:root=ET.fromstring(raw,parser=parser)
    except ET.ParseError as exc:raise ValueError('Invalid destruction XML: '+str(exc)) from exc
    if root.tag!='Effect':raise ValueError('This is not a BattleForge Effect XML resource.')
    return root


def nodes(root,path=()):
    yield path,root
    for i,child in enumerate(root):
        if isinstance(child.tag,str):yield from nodes(child,path+(i,))


def node_at(root,path):
    node=root
    for index in path:node=node[index]
    return node


def label(node):
    if node.tag=='Effect':return 'Destruction Settings'
    if node.tag=='Element':return ('Debris: ' if node.get('type')=='PhysicObject' else '')+(node.get('name') or node.get('type','Effect Element'))
    if node.tag=='Track':return node.get('type','')+' Curve'
    if node.tag=='Entry':return 'Key at '+node.get('index','0')
    if node.tag=='Static':return node.get('type','Setting')
    if node.tag=='Link':return 'Attachment'
    return str(node.tag)


def validate(root,require_resources=False):
    length=float(root.get('length','5'))
    if not math.isfinite(length) or length<=0:raise ValueError('Duration must be positive.')
    if require_resources:
        for element in root.iter('Element'):
            if element.get('type')=='PhysicObject' and not element.get('resource','').strip():
                raise ValueError('Choose a model filename for every debris piece.')
    for track in root.iter('Track'):
        duration=float(track.get('length',str(length)))
        if not math.isfinite(duration) or duration<=0:raise ValueError('Curve duration must be positive.')
        keys=track.findall('Entry');times=[float(k.get('index','0')) for k in keys]
        if not all(math.isfinite(t) for t in times) or any(a>=b for a,b in zip(times,times[1:])):
            raise ValueError('Curve key times must be finite and increase.')
        for key in keys:
            for name,value in key.attrib.items():
                if name.startswith('value') and not math.isfinite(float(value)):raise ValueError('Curve values must be finite.')
    for node in root.iter('Static'):
        if node.get('type')=='Priority' and not math.isfinite(float(node.get('value','0'))):raise ValueError('Priority must be finite.')


def update(raw,path,attributes):
    root=parse(raw);target=node_at(root,path)
    changes={k:str(v) for k,v in attributes.items() if target.get(k)!=str(v)}
    if not changes:return raw
    target.attrib.update(changes);validate(root)
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)


def add(raw,path,kind):
    root=parse(raw);target=node_at(root,path)
    if kind=='PIECE':
        names={n.get('name') for n in root.iter('Element')};index=1
        while f'Debris{index}' in names:index+=1
        piece=ET.SubElement(root,'Element',{'type':'PhysicObject','name':f'Debris{index}','resource':''})
        ET.SubElement(piece,'Link',dict(parent='',slot='',destinationslot='',world='0',floor='0',node='0',aim='0',span='0'))
        ET.SubElement(piece,'Static',{'type':'Priority','value':'3'})
    elif kind=='KEY':
        if target.tag=='Entry':target=node_at(root,path[:-1])
        if target.tag!='Track':raise ValueError('Select a curve or one of its keys first.')
        keys=target.findall('Entry')
        if len(keys)>1:
            left,right=max(zip(keys,keys[1:]),key=lambda pair:float(pair[1].get('index','0'))-float(pair[0].get('index','0')))
            time=(float(left.get('index','0'))+float(right.get('index','0')))/2
            attrs=dict(left.attrib);attrs['index']=format(time,'.8g')
            target.insert(list(target).index(right),ET.Element('Entry',attrs))
        else:
            attrs=dict(keys[0].attrib) if keys else {'value':'0'}
            attrs['index']='1' if keys and float(keys[0].get('index','0'))<1 else '0'
            entry=ET.Element('Entry',attrs)
            target.insert(0,entry) if keys and attrs['index']=='0' else target.append(entry)
    else:raise ValueError('Unsupported XML operation')
    validate(root);return ET.tostring(root,encoding='utf-8',xml_declaration=True)


def remove(raw,path):
    if not path:raise ValueError('The destruction settings cannot be removed.')
    root=parse(raw);parent=node_at(root,path[:-1]);target=node_at(root,path)
    if target.tag=='Entry' and len(parent.findall('Entry'))<=1:raise ValueError('Keep at least one key in a curve.')
    parent.remove(target);validate(root)
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)
