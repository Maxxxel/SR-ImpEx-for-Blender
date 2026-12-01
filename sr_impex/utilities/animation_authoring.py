"""BF timing generation rules from CSkBFAnimTimings, independent of Blender."""
import math


def milliseconds(seconds):
    value=float(seconds)*1000.
    if not math.isfinite(value) or value<0:
        raise ValueError('Animation duration must be finite and nonnegative')
    return math.floor(value+.5)


def marker_timings(markers,duration_ms,animation_crc,marker_class):
    """GetAnimTimeingsByMarkers: filter class; time is a whole-clip fraction."""
    return [dict(cast_ms=math.floor(float(m['time'])*duration_ms+.5),
                 resolve_ms=duration_ms,direction=list(m.get('direction',(0.,0.,0.))),
                 animation_marker_id=animation_crc)
            for m in markers if int(m.get('is_spawn_animation',0))==marker_class]


def job_timings(segments):
    """GetAnimTimeingsByJobs: cumulative segment ends, omit last if multi-job.

    segments are in native job order, with duration_ms already rounded for
    each selected clip range. Each event keeps its own segment's file CRC.
    """
    events=[];total=0
    for duration_ms,animation_crc in segments:
        total+=int(duration_ms)
        events.append(dict(cast_ms=total,resolve_ms=0,direction=[0.,0.,0.],
                           animation_marker_id=int(animation_crc)))
    if len(events)>1:events.pop()
    for event in events:event['resolve_ms']=total
    return events


def job_order(ranges):
    """Native 10C0C19B: insert before the first start >= the new end.

    The native generator compares each job's first variant. Overlapping
    ranges retain definition order, including full-range separate clips.
    """
    order=[]
    for index,(_,end) in enumerate(ranges):
        insertion=next((i for i,old in enumerate(order) if end<=ranges[old][0]),len(order))
        order.insert(insertion,index)
    return order
