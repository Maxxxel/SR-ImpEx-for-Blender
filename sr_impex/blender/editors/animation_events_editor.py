"""Compact, transactional editing of every BF animation marker/timing record."""
import json
from copy import deepcopy
import bpy
from bpy.props import (StringProperty,IntProperty,FloatProperty,FloatVectorProperty,
                       BoolProperty,CollectionProperty,PointerProperty,EnumProperty)


class AnimationEvent(bpy.types.PropertyGroup):
    source:StringProperty(options={'HIDDEN'})
    time:FloatProperty(name='Time',min=0.,max=1.,precision=4,
        description='Fraction of the whole animation: 0 is the start, 1 is the end')
    position:FloatVectorProperty(name='Position',size=3,subtype='TRANSLATION',
        description='Stored model-local marker position; use locators for projectile spawn positions')
    direction:FloatVectorProperty(name='Direction',size=3,subtype='DIRECTION',
        description='Model-local hit direction; zero uses ordinary attacker-to-target pushback')
    marker_class:StringProperty(name='Marker Class',default='0',
        description='Engine class: 0 melee, 1 spawn; preserve other imported numeric classes')
    offset:IntProperty(name='Event (ms)',min=0,
        description='Gameplay event offset from the start of this animation sequence')
    duration:IntProperty(name='Total (ms)',min=0,
        description='Total sequence duration, including recovery after this event')
    crc:StringProperty(name='Animation CRC',default='0',
        description='File-base CRC used to select the visual animation; automatically generated in normal editing')


class AnimationEventDraft(bpy.types.PropertyGroup):
    markers:CollectionProperty(type=AnimationEvent)
    timings:CollectionProperty(type=AnimationEvent)
    marker_index:IntProperty(default=0,min=0)
    timing_index:IntProperty(default=0,min=0)
    manual:BoolProperty(name='Custom Gameplay Timings',default=False,
        description='Edit timing records directly instead of generating them from markers or clip phases; matching gameplay must support the events')
    model:StringProperty(options={'HIDDEN'})
    target:StringProperty(options={'HIDDEN'})
    mode_index:IntProperty(options={'HIDDEN'})
    variant_index:IntProperty(options={'HIDDEN'})


def _editor():
    from . import animation_set_editor
    return animation_set_editor


def _draft(context):return context.window_manager.sr_animation_events


def _target(draft):
    editor=_editor();model=editor._active_model();state=editor._state()
    if not model or model.name!=draft.model:
        raise ValueError('Select the original model and reopen Animation Events')
    try:variant=state.mode_keys[draft.mode_index].variants[draft.variant_index]
    except IndexError as exc:raise ValueError('Animation selection changed; reopen Animation Events') from exc
    if str(variant.as_pointer())!=draft.target:
        raise ValueError('Animation selection changed; reopen Animation Events')
    return model,variant


def _fill(collection,records,kind):
    collection.clear()
    for record in records:
        event=collection.add();event.source=json.dumps(record)
        event.direction=record.get('direction',(0.,0.,0.))
        if kind=='MARKER':
            event.time=record.get('time',0.);event.position=record.get('position',(0.,0.,0.))
            event.marker_class=str(record.get('is_spawn_animation',0))
        else:
            event.offset=record.get('cast_ms',0);event.duration=record.get('resolve_ms',0)
            event.crc=str(record.get('animation_marker_id',0))


def records(collection,kind):
    result=[]
    for event in collection:
        value=json.loads(event.source) if event.source else {}
        value['direction']=list(event.direction)
        if kind=='MARKER':
            marker_class=int(event.marker_class,0) if event.marker_class.lower().startswith('0x') else int(event.marker_class)
            if not -0x80000000<=marker_class<=0x7fffffff:raise ValueError('Marker class must fit the stored 32-bit word')
            value.update(time=float(event.time),position=list(event.position),is_spawn_animation=marker_class)
        else:
            crc=int(event.crc,0) if event.crc.lower().startswith('0x') else int(event.crc)
            if not 0<=crc<=0xffffffff:raise ValueError('Animation CRC must fit an unsigned 32-bit word')
            if event.offset>event.duration:raise ValueError('Gameplay event must occur within its total duration')
            value.update(cast_ms=event.offset,resolve_ms=event.duration,animation_marker_id=crc)
        result.append(value)
    return result


def apply_markers(variant,markers):
    editor=_editor()
    @editor._without_property_updates
    def apply():
        changed=editor._current_markers(variant)!=markers
        source=json.loads(variant.source_marker) if variant.source_marker else {}
        source['markers']=deepcopy(markers);variant.source_marker=json.dumps(source)
        variant.markers_empty=not markers;variant.marker_has=bool(markers)
        if markers:
            first=markers[0];variant.marker_time=first['time']
            variant.marker_pos=first.get('position',(0.,0.,0.))
            variant.marker_dir=first.get('direction',(0.,0.,0.))
            variant.marker_is_spawn=bool(first.get('is_spawn_animation',0))
        variant.events_edited=variant.events_edited or changed
        variant.selected_marker=min(variant.selected_marker,max(0,len(markers)-1))
    apply()


def load(context,mode_index,variant_index):
    editor=_editor();model=editor._active_model();variant=editor._state().mode_keys[mode_index].variants[variant_index]
    draft=_draft(context)
    draft.model=model.name;draft.target=str(variant.as_pointer())
    draft.mode_index=mode_index;draft.variant_index=variant_index;draft.manual=variant.manual_timings
    markers=editor._current_markers(variant)
    _fill(draft.markers,markers,'MARKER');draft.marker_index=min(variant.selected_marker,max(0,len(markers)-1))
    timing=json.loads(variant.source_timing) if variant.source_timing else {}
    events=editor._authored_timing_events(editor._state(),mode_index,variant_index,markers)
    if events is None:events=timing.get('timings',[dict(cast_ms=variant.timing_cast_ms,
        resolve_ms=variant.resolve_ms,direction=list(variant.timing_dir),animation_marker_id=int(variant.timing_marker_id or 0))])
    _fill(draft.timings,events,'TIMING');draft.timing_index=0
    return draft


class DRS_UL_AnimationEvents(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        is_marker=active_propname=='marker_index'
        layout.label(text=f'{"Marker" if is_marker else "Event"} {index+1}')
        if is_marker:layout.prop(item,'time',text='')
        else:layout.prop(item,'offset',text='')


class DRS_OT_AnimationEventChange(bpy.types.Operator):
    bl_idname='drs.animation_event_change';bl_label='Edit Event List';bl_options={'INTERNAL'}
    bl_description='Add an event, or remove the selected event from this draft'
    kind:EnumProperty(items=[('MARKER','Marker',''),('TIMING','Timing','')])
    remove:BoolProperty(default=False)
    def execute(self,context):
        draft=_draft(context)
        try:_,variant=_target(draft)
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        is_marker=self.kind=='MARKER';items=draft.markers if is_marker else draft.timings
        index_name='marker_index' if is_marker else 'timing_index';index=getattr(draft,index_name)
        if self.remove:
            if 0<=index<len(items):items.remove(index)
            setattr(draft,index_name,min(index,max(0,len(items)-1)))
        else:
            item=items.add()
            if is_marker:
                item.time=.5;item.marker_class='1' if int(_editor()._state().mode_keys[draft.mode_index].vis_job)==3 else '0'
            else:
                item.duration=variant.resolve_ms;item.offset=min(variant.timing_cast_ms,item.duration)
                item.crc=variant.timing_marker_id or '0'
            setattr(draft,index_name,len(items)-1)
        return {'FINISHED'}


class DRS_OT_AnimationEvents(bpy.types.Operator):
    bl_idname='drs.animation_events';bl_label='Animation Events';bl_options={'UNDO','INTERNAL'}
    bl_description='Add, remove and edit all markers; gameplay timings are generated automatically unless customized'
    mode_index:IntProperty(default=-1);variant_index:IntProperty(default=-1)
    def invoke(self,context,event):
        state=_editor()._state()
        if self.mode_index<0:self.mode_index=state.active_mode_key
        if not 0<=self.mode_index<len(state.mode_keys):return {'CANCELLED'}
        if self.variant_index<0:self.variant_index=state.mode_keys[self.mode_index].active_variant
        try:load(context,self.mode_index,self.variant_index)
        except (ValueError,IndexError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self,width=540)
    def draw(self,context):
        draft=_draft(context);layout=self.layout
        for kind,name in [('MARKER','Markers'),('TIMING','Gameplay Timings')]:
            if kind=='TIMING':
                layout.prop(draft,'manual')
                if not draft.manual:continue
            items='markers' if kind=='MARKER' else 'timings'
            active='marker_index' if kind=='MARKER' else 'timing_index'
            box=layout.box();box.label(text=name)
            row=box.row();row.template_list('DRS_UL_AnimationEvents',kind,draft,items,draft,active,rows=3)
            column=row.column(align=True)
            op=column.operator('drs.animation_event_change',text='',icon='ADD');op.kind=kind
            op=column.operator('drs.animation_event_change',text='',icon='REMOVE');op.kind=kind;op.remove=True
            collection=getattr(draft,items);index=getattr(draft,active)
            if not 0<=index<len(collection):continue
            value=collection[index];box.use_property_split=True;box.use_property_decorate=False
            for prop in (('time','position') if kind=='MARKER' else ('offset','duration')):box.prop(value,prop)
            for axis,label in enumerate(('Direction X','Y','Z')):
                box.prop(value,'direction',index=axis,text=label)
            if context.scene.sr_ska_debug_view:box.prop(value,'marker_class' if kind=='MARKER' else 'crc')
    def execute(self,context):
        draft=_draft(context);editor=_editor()
        try:
            model,variant=_target(draft)
            markers=records(draft.markers,'MARKER')
            timings=records(draft.timings,'TIMING') if draft.manual else None
            names=('source_marker','source_timing','source_phase','manual_timings','events_edited',
                   'markers_empty','marker_has','selected_marker','marker_time','marker_pos',
                   'marker_dir','marker_is_spawn','timing_marker_id')
            snapshot={name:(list(getattr(variant,name)) if name in ('marker_pos','marker_dir') else getattr(variant,name)) for name in names}
            old_manual=variant.manual_timings
            apply_markers(variant,markers);variant.selected_marker=draft.marker_index
            variant.manual_timings=draft.manual
            if draft.manual:
                source=json.loads(variant.source_timing) if variant.source_timing else {}
                source['timings']=timings
                if timings:source.update(timings[0])
                variant.source_timing=json.dumps(source)
            elif old_manual:
                variant.events_edited=True;variant.source_phase=''
            try:editor._write_state_to_blob(model)
            except ValueError:
                # A failed timing rebuild must not leave a half-applied edit.
                @editor._without_property_updates
                def restore():
                    for name,value in snapshot.items():setattr(variant,name,value)
                restore()
                raise
        except (ValueError,IndexError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


CLASSES=(AnimationEvent,AnimationEventDraft,DRS_UL_AnimationEvents,DRS_OT_AnimationEventChange,DRS_OT_AnimationEvents)

def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.WindowManager.sr_animation_events=PointerProperty(type=AnimationEventDraft)

def unregister():
    del bpy.types.WindowManager.sr_animation_events
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
