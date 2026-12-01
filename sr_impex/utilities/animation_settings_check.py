"""Read-only artist diagnostics for saved AnimationSet/EffectSet settings."""
import math


def check_settings(blob,kind):
    """Return (severity, message) pairs; preserve source values and valid silence."""
    issues=[]
    def add(level,where,text):issues.append((level,f'{where}: {text}'))
    def records(value,where):
        if not isinstance(value,list):
            add('ERROR',where,'settings are unreadable. Reload a working model copy.');return []
        result=[]
        for i,item in enumerate(value,1):
            if not isinstance(item,dict):add('ERROR',f'{where} {i}','settings are unreadable. Reload a working model copy.')
            else:result.append((i,item))
        return result
    def number(value,where,label):
        try:valid=not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value)
        except OverflowError:valid=False
        if not valid:
            add('ERROR',where,f'{label} must be a finite number.');return None
        return value
    def weight(value,where):
        value=number(value,where,'Chance')
        if value is not None and (value<0 or value!=int(value)):
            add('ERROR',where,'chance must be a nonnegative whole percentage.');return None
        return int(value) if value is not None else None
    if kind=='AnimationSetJSON':
        for i,entry in records(blob.get('mode_keys',[]),'Animation Set'):
            label=entry.get('role') or f'Animation {i}'
            where=f'{label} / '+('Base' if entry.get('special_mode',0)==0 else f'Mode {entry.get("special_mode")}')
            total=0;assigned=0;complete=True
            for j,variant in records(entry.get('variants',[]),where):
                name=variant.get('file','')
                if not isinstance(name,str):add('ERROR',where,'choose an animation filename.');continue
                if not name:continue # Unassigned placeholders are not exported.
                assigned+=1
                chance=weight(variant.get('weight',100),where)
                if chance is None:complete=False
                else:total+=chance
                start=number(variant.get('start',0.),where,'Range Start')
                end=number(variant.get('end',1.),where,'Range End')
                if start is not None and end is not None and end<start:
                    add('WARNING',where,'Range End is before Range Start. Review the clip range before export.')
            if assigned and complete and total!=100:
                add('WARNING',where,f'animation chances total {total}%. Use Normalize to 100% in Animation Set Editor.')
    elif kind=='EffectSetJSON':
        for i,entry in records(blob.get('effects',[]),'Effect Set'):
            name=entry.get('action') or f'Animation {i}'
            if not isinstance(name,str):
                add('ERROR','Effect Set','choose an animation filename.');continue
            for j,event in records(entry.get('keyframes',[]),f'Effects for {name}'):
                where=f'Effects for {name}, event {j}'
                at=number(event.get('time',0.),where,'Time')
                if at is not None and not 0<=at<=1:
                    add('WARNING',where,'Time is outside the clip. Choose a value from 0 to 1.')
                rows=records(event.get('variants',[]),where);total=0;complete=True
                if not rows:add('WARNING',where,'no resources assigned. Choose a resource in Effect Selector.')
                for k,variant in rows:
                    chance=weight(variant.get('weight',100),where)
                    if chance is None:complete=False
                    else:total+=chance
                    resource=variant.get('name','')
                    if not isinstance(resource,str) or (not resource.strip() and chance is not None and chance>0):
                        add('WARNING',where,f'resource {k} is empty. Choose a file in Effect Selector.')
                if complete and total>100:
                    add('WARNING',where,f'resource chances total {total}%; later resources may never play. Normalize them in Effect Set Editor.')
                if event.get('keyframe_type')==0:
                    for label,key,default in (('Volume','volume',1.),('Pitch Min','pitch_shift_min',0.),('Pitch Max','pitch_shift_max',0.)):
                        value=number(event.get(key,default),where,label)
                        if value is not None and key.startswith('pitch_') and value<=-1:
                            add('WARNING',where,f'{label} does not produce a positive playback rate. Use a value above -1.')
                offset=event.get('offset',[0.,0.,0.])
                if not isinstance(offset,(list,tuple)) or len(offset)!=3:
                    add('ERROR',where,'Offset needs three coordinates.')
                elif event.get('keyframe_type') in (1,2):
                    for label,value in zip('XYZ',offset):number(value,where,'Offset '+label)
                elif event.get('keyframe_type') in (3,4):
                    number(offset[0],where,'Fade Duration')
    return issues
