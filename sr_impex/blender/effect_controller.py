"""BF FX master controllers: independent SKA time and named joint attachments.

LoadController 10E09940, ApplyTrackData(Anim) 10E05F20, LoadLinkBinary
10E04E60 and SetControllerJoint 10DFA910. All resource IO is build-time only.
"""
from dataclasses import dataclass
import math
import uuid

import bpy


@dataclass
class Controller:
    rig: object
    strip: object
    ska: object
    root: object
    tracks: object
    start: float
    duration: float
    bones: dict
    skeleton_resource: str
    animation_resource: str

    def update(self, time):
        # Native writes expression.normalized_time directly, with no elapsed-time
        # fallback and no Anim clamp. SKA's own addressing decides loop/clamp.
        value = float(self.tracks.value(3, time-self.start, 0., self.duration))
        if not math.isfinite(value):
            raise ValueError('FX controller Anim curve produced a non-finite time')
        self.strip.strip_time = value * self.ska.frame_length


def load(session, master, asset, root, tracks, start, duration):
    skeleton_name = getattr(master, 'skeleton_file', '')
    animation_name = getattr(master, 'animation_file', '')
    if not skeleton_name or not animation_name:
        return None  # Same two-nonempty-path gate as ParseBinary.
    from sr_impex.definitions.drs_definitions import DRS
    from sr_impex.definitions.ska_definitions import SKA
    from sr_impex.utilities.drs_utility import setup_armature
    from sr_impex.blender.animation_utils import import_ska_animation
    from sr_impex.utilities.skeleton_metadata import SOURCE_NAME
    from sr_impex.blender.effect_preview import OWNER

    resource = session.resolve(skeleton_name, asset, 'meshes')
    animation = session.resolve(animation_name, asset, 'meshes')
    key = (str(resource.source), resource.name)
    if key not in session.controller_resources:
        session.controller_resources[key] = DRS().read(resource.read())
    drs = session.controller_resources[key]
    if drs.csk_skeleton is None:
        raise ValueError(f'FX controller {skeleton_name} has no skeleton')
    key = (str(animation.source), animation.name)
    if key not in session.controller_animations:
        session.controller_animations[key] = SKA().read(str(animation.materialize(session.cache)))
    ska = session.controller_animations[key]
    rig, bones = setup_armature(session.collection, drs, locator_prefix='FX Controller ')
    rig[OWNER] = True; rig.data[OWNER] = True
    rig.parent = root; rig.hide_select = True; rig.hide_render = True
    for collection in rig.users_collection: collection[OWNER] = True
    import_ska_animation(ska, rig, bones, 'FX Controller '+uuid.uuid4().hex)
    action = rig.animation_data.action; action[OWNER] = True
    slot = rig.animation_data.action_slot
    rig.animation_data.action = None
    nla = rig.animation_data.nla_tracks.new()
    strip = nla.strips.new('FX Controller', math.floor(session.frame_start+start*session.fps), action)
    if slot: strip.action_slot = slot
    strip.action_frame_start = 0; strip.action_frame_end = ska.frame_length
    strip.frame_end = max(strip.frame_start+1, session.frame_start+(start+duration)*session.fps)
    strip.use_animated_time = True
    strip.use_animated_time_cyclic = bool(ska.repeat == 1)
    strip.extrapolation = 'HOLD'
    rig.data.show_names = False; rig.data.display_type = 'STICK'
    rig.hide_set(True)
    names = {bone.name:bone.name for bone in rig.data.bones}
    names.update({bone.get(SOURCE_NAME):bone.name for bone in rig.data.bones if bone.get(SOURCE_NAME)})
    result = Controller(rig, strip, ska, root, tracks, start, duration, names,
                        skeleton_name, animation_name)
    result.update(session.elapsed())
    return result
