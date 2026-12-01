"""BF CFxTrackQuaternion runtime path (10E23F10), in engine WXYZ order.

This path uses addressed time directly after floor/ceil lookup, ignores the
table's Bezier selector, and neither hemisphere-flips nor normalizes its result.
Keep those choices separate from conventional shortest-arc Blender slerp.
"""
from bisect import bisect_left
import math
from .effect_tracks import address_time, components


def from_euler(angles):
    x, y, z = (value * .5 for value in components(angles))
    sx, cx = math.sin(x), math.cos(x)
    sy, cy = math.sin(y), math.cos(y)
    sz, cz = math.sin(z), math.cos(z)
    return (cx*cy*cz + sx*sy*sz, sx*cy*cz - cx*sy*sz,
            cx*sy*cz + sx*cy*sz, cx*cy*sz - sx*sy*cz)


def interpolate(a, b, time):
    dot = sum(x*y for x, y in zip(a, b))
    sine = math.sqrt(max(0., min(1., 1. - dot*dot)))
    if dot >= .9998000264167786:
        right = time + sine*sine*(time - time*time*time)*.1666666716337204
        left = 1. - right*dot - time*time*sine*sine*.5
    else:
        if sine == 0.:
            raise ValueError('BF quaternion curve has an antipodal singularity')
        angle = math.asin(sine)*time
        right = math.sin(angle)/sine
        left = math.cos(angle) - right*dot
    return tuple(left*x + right*y for x, y in zip(a, b))


def prepare(track):
    return tuple(key.frame for key in track.entries), tuple(from_euler(key.data) for key in track.entries)


def sample(track, elapsed, duration=1., prepared=None):
    keys = track.entries
    if not keys:
        raise ValueError('Quaternion FX track has no keys')
    times, values = prepared if prepared is not None else prepare(track)
    if len(keys) == 1:
        return values[0]
    at = address_time(track, elapsed, duration)
    # Native FUN_1009EBD0 is lower_bound, including equality at stored keys.
    index = bisect_left(times, at)
    if index == 0:
        return values[0]
    if index == len(keys):
        return values[-1]
    return interpolate(values[index-1], values[index], at)


def group_value(tracks, elapsed, duration):
    """Compile immutable FX key data once per preview TrackSet."""
    cache = getattr(tracks, '_bf_rotation_keys', None)
    if cache is None:
        cache = {}; tracks._bf_rotation_keys = cache
    result = (1.,0.,0.,0.)
    for track in tracks.groups.get(1, ()):
        key = id(track)
        if key not in cache: cache[key] = prepare(track)
        result = multiply(sample(track, elapsed, duration, cache[key]), result)
    return result


def multiply(a, b):
    """Hamilton product; BF folds a new track on the left (10DE6BE0)."""
    w, x, y, z = a
    v, i, j, k = b
    return (w*v-x*i-y*j-z*k, w*i+x*v+y*k-z*j,
            w*j-x*k+y*v+z*i, w*k+x*j-y*i+z*v)


def matrix_rows(q):
    """Stored BF basis vectors interpreted as columns by the direction consumer.

    Do not normalize q: the engine's matrix setter uses its actual components.
    """
    w, x, y, z = q
    return ((1-2*(y*y+z*z), 2*(x*y+w*z), 2*(x*z-w*y)),
            (2*(x*y-w*z), 1-2*(x*x+z*z), 2*(y*z+w*x)),
            (2*(x*z+w*y), 2*(y*z-w*x), 1-2*(x*x+y*y)))
