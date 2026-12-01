# animation_set_editor.py — Minimal, standalone AnimationSet Editor window
# Blender 4.x

from __future__ import annotations
import json
from copy import deepcopy
from functools import wraps
from . import ik_atlas_editor
import hashlib
import os
import re
from typing import Dict, Optional, Tuple

import math
from mathutils import Vector, Quaternion, Matrix
from sr_impex.blender.transform_utils import find_game_orientation


import bpy
from bpy.props import (
    StringProperty,
    IntProperty,
    FloatProperty,
    BoolProperty,
    CollectionProperty,
    PointerProperty,
    EnumProperty,
    FloatVectorProperty,
)

# ---------------------------------------------------------------------------
# Abilities / actions
# ---------------------------------------------------------------------------

from sr_impex.definitions.abilities import (
    must_have_abilities,
    situational_abilities,
    additional_abilities,
)

from sr_impex.definitions.enums import AnimationType as DRS_ANIM_TYPE

from sr_impex.utilities.drs_resolvers import resolve_action_from_blob_name as _resolve_action_name
from sr_impex.utilities.animation_ids import (
    animation_file_crc, preserve_animation_crc, timing_hovering, with_timing_hovering,
)
from sr_impex.utilities.animation_profiles import (
    BASIC_DEFAULTS, FLOAT32_MAX, PROFILE_ITEMS, starter_abilities, mapping_disabled_reason,
)


_ANIMTYPE_BY_ID = {v: k for k, v in DRS_ANIM_TYPE.items()}

_ACTIONS_ENUM_CACHE = None
_ACTIONS_ENUM_COUNT = -1
_ANIMSET_LOADING = False


def _without_property_updates(function):
    """Loading saved metadata must not schedule authoring edits for later."""
    @wraps(function)
    def load(*args, **kwargs):
        global _ANIMSET_LOADING
        previous = _ANIMSET_LOADING
        _ANIMSET_LOADING = True
        try:
            return function(*args, **kwargs)
        finally:
            _ANIMSET_LOADING = previous
    return load

# Stronger enum cache invalidation (by names signature)
_ACTIONS_ENUM_SIG = ""

# ---------------------------------------------------------------------------
# Actions: UI / Name-Handling
# ---------------------------------------------------------------------------

def _ensure_action_name_props(act: bpy.types.Action) -> str:
    """
    Stellt sicher, dass 'raw_name' und 'ui_name' auf der Action gesetzt sind.
    Gibt den UI-Namen zurück.
    """
    try:
        raw = act.get("raw_name", None)
    except Exception:
        raw = None

    if not raw:
        raw = act.name or ""
        try:
            act["raw_name"] = raw
        except Exception:
            pass

    def _derive_ui_name(src: str) -> str:
        base = (src or "").strip()
        if base.lower().endswith(".ska"):
            base = base[:-4]

        short = base
        if "-" in short:
            short = short.rsplit("-", 1)[-1]

        # häufiges Muster: skel_<race>_<ability...> -> <ability...>
        if short.startswith("skel_") and short.count("_") >= 2:
            short = short.split("_", 2)[2]

        return short or base or (src or "")

    short_from_raw = _derive_ui_name(raw)
    short_from_name = _derive_ui_name(act.name or "")

    # Dropdown label should follow live Action datablock rename by artists.
    # raw_name is only a fallback for imported data.
    short = short_from_name or short_from_raw

    try:
        act["ui_name"] = short
    except Exception:
        pass

    return short


def _actions_sig():
    try:
        names = sorted(a.name for a in bpy.data.actions if not a.get("_sr_flow_preview"))
        # small & stable
        return hashlib.sha1(("\n".join(names)).encode("utf-8")).hexdigest()
    except Exception:  # pylint: disable=broad-exception-caught
        return ""


def _invalidate_actions_enum():
    global _ACTIONS_ENUM_CACHE, _ACTIONS_ENUM_COUNT, _ACTIONS_ENUM_SIG  # pylint: disable=global-statement
    _ACTIONS_ENUM_CACHE = None
    _ACTIONS_ENUM_COUNT = -1
    _ACTIONS_ENUM_SIG = ""


def _actions_enum(_self, _ctx):
    global _ACTIONS_ENUM_CACHE, _ACTIONS_ENUM_COUNT, _ACTIONS_ENUM_SIG  # pylint: disable=global-statement
    acts = bpy.data.actions
    sig = _actions_sig()
    if (_ACTIONS_ENUM_CACHE is None) or (sig != _ACTIONS_ENUM_SIG):
        # baue (identifier, label)-Paare
        pairs = []
        for act in acts:
            if act.get("_sr_flow_preview"):continue
            ui = _ensure_action_name_props(act)
            ident = act.name           # technischer Schlüssel bleibt der echte Action-Name
            label = ui or ident        # UI-Label
            pairs.append((ident, label))

        # nach Label sortieren, damit es schön aussieht
        pairs.sort(key=lambda p: p[1].lower())

        items = [("NONE", "<None>", "")]
        items.extend((ident, label, "") for ident, label in pairs)

        _ACTIONS_ENUM_CACHE = items
        _ACTIONS_ENUM_COUNT = len(acts)
        _ACTIONS_ENUM_SIG = sig
    return _ACTIONS_ENUM_CACHE


def _iter_all_abilities() -> dict:
    merged = {}
    for src in (
        must_have_abilities or {},
        situational_abilities or {},
        additional_abilities or {},
    ):
        merged.update(src or {})
    return merged


def _build_vis_maps() -> Tuple[dict, dict, dict]:
    """vis_id -> label (Ability), ability, role."""
    v_to_label, v_to_ability, v_to_role = {}, {}, {}
    for ability_name, ability_data in _iter_all_abilities().items():
        for comp in ability_data.get("components", []) or []:
            vid = comp.get("vis_job_id")
            if vid is None:
                continue
            try:
                vid = int(vid)
            except:  # pylint: disable=bare-except
                continue
            v_to_label[vid] = ability_name
            v_to_ability[vid] = ability_name
            v_to_role[vid] = (comp.get("role") or "").strip()
    return v_to_label, v_to_ability, v_to_role


VIS_JOB_MAP, VIS_JOB_TO_ABILITY, VIS_JOB_TO_ROLE = _build_vis_maps()
VIS_JOB_ENUM = [
    (str(k), f"{VIS_JOB_MAP.get(k, 'Unknown')} ({k})", "")
    for k in sorted(VIS_JOB_MAP.keys())
]
VIS_JOB_DEFAULT = VIS_JOB_ENUM[0][0] if VIS_JOB_ENUM else "0"

# These slots have matching entries in the installed BF JobMap. Allocating one
# configures the model only; the gameplay ability must use the reported tag.
_GENERIC_SLOTS = {
    'Ability (Cast / Resolve)': ('Firelance (Emberstrike)', 'GroundPounder (Tremor)',
        'Paralyze', 'Exhaust', 'UnholyArmor', 'Frenzy', 'SummonSkeletons'),
    'Ability (Start / Loop / End)': ('ThrowFlames', 'ThrowShadowFlames',
        'Conflagration', 'Heal Channel', 'Paralyze Channel', 'FrostBeam', 'FireStream'),
}
_BASIC_PICKER_NAMES = frozenset(must_have_abilities) | frozenset((
    'Attack', 'Cast (Ground Only)', 'Cast (Ground & Air)',
))
_FRIENDLY_NAMES = {'HitFromBack':'Hit (Back)', 'HitFromFront':'Hit (Front)',
                   'HitFromLeft':'Hit (Left)', 'HitFromRight':'Hit (Right)',
                   'PushBackStandUp':'Knockdown / Get Up', 'Die':'Death'}


def _generic_slot_candidate(name, mode):
    model = _active_model()
    if model is None or _model_profile(model) in {'STATIC', 'ANIMATED_OBJECT'}:
        return None
    state = _state()
    # A tag is a gameplay-level selection; avoid reusing it in another bank.
    used_jobs = {int(m.vis_job) for m in state.mode_keys}
    used_tags = {int(t.get('animation_tag_id', t.get('tag_id', 0)))
                 for t in _read_blob(model).get('timings', [])}
    for entry in state.mode_keys:
        spec = _visjob_timing_spec(int(entry.vis_job), entry.role)
        if spec:used_tags.add(int(spec['tag_id']))
    for entry in _GENERIC_SLOTS.get(name, ()):
        data = _iter_all_abilities().get(entry, {})
        components = data.get('components', ())
        timing = next(iter(data.get('timings', ())), None)
        if not components or not timing or any(int(c['vis_job_id']) in used_jobs for c in components):
            continue
        tag = int(timing['tag_id'])
        if tag in used_tags:
            continue
        if not _ability_disabled_reason(entry, mode):
            return entry, tag
    return None


def _infer_ability_for_visjob(vis_id: int, _st=None) -> str:
    # O(1) – direct mapping is enough for labels/grouping
    return VIS_JOB_TO_ABILITY.get(vis_id, f"Animation {vis_id} (unidentified)")


def _display_ability(mk):
    label = mk.artist_label or _infer_ability_for_visjob(int(mk.vis_job))
    return _FRIENDLY_NAMES.get(label, label)

_CURRENT_MODEL = None

def _model_profile(col):
    if col is None:return ''
    profile=col.get('_sr_animation_profile','')
    if profile:return profile
    if 'sr_impex_meshgrid_blob' in col:return 'BUILDING'
    return {'object':'STATIC','animated_object':'ANIMATED_OBJECT','unit':'UNIT'}.get(col.get('_sr_model_type',''),'')


def _ability_disabled_reason(name,mode,col=None):
    if col is None:col=_active_top_drsmodel()
    components=_iter_all_abilities().get(name,{}).get('components',[])
    return mapping_disabled_reason(_model_profile(col),[c['vis_job_id'] for c in components],mode)


def _draw_object_animation_help(layout,col):
    if _model_profile(col)!='ANIMATED_OBJECT':return
    layout.label(text='Objects automatically use Base Idle.',icon='INFO')
    st=_state()
    layout.prop(st,'show_scripted_help',text='Scripted animations',emboss=False,
                icon='TRIA_DOWN' if st.show_scripted_help else 'TRIA_RIGHT')
    if st.show_scripted_help:
        box=layout.box()
        for line in ('Extra clips need a map script.',
                     'Create an Action and export it as SKA.',
                     'The map author triggers that filename',
                     'at an event, once or in a loop.',
                     'No extra AnimationSet entry is needed.'):
            box.label(text=line)


def _ability_rows(st,mode):
    items = []  # (display_label, representative_index)
    seen_groups = set()

    for i, mk in enumerate(st.mode_keys):
        if int(mk.special_mode) != mode:
            continue
        ab = _display_ability(mk)
        source_role = mk.role or ""
        role = (mk.role or "").lower()

        # A lone imported Resolve job must remain editable too.
        if "resolve" in role and any('cast' in _role_tokens(m.role) and
                'resolve' not in _role_tokens(m.role) for _,m in _phase_group(st,i)):
            continue

        # group S/L/E by (ability,special) so we list them once
        if role.endswith("start") or role.endswith("loop") or role.endswith("end"):
            if role.find("modechannel") >= 0:
                continue
            key = (ab, mk.special_mode, "SLE")
            if key in seen_groups:  # already added
                continue
            seen_groups.add(key)
            items.append((f"{ab} — Loop Set", i))
            continue

        # cast-like entries (ground/air are separate visjobs -> separate rows)
        suffix = ""

        if "Cast" in source_role:
            if "Ground" in source_role:
                suffix = " (Ground)"
            elif "Air" in source_role:
                suffix = " (Air)"
            items.append((f"{ab} — Cast{suffix}", i))
            continue

        # plain entries (walk/run/idle etc.)
        # role_lbl = role.replace("_", " ").title() if role else "Normal"
        items.append((f"{ab}", i))

    return items


def _compact_editor(context):
    region=context.region
    return bool(region and region.type=='UI' and
                region.width/max(.1,context.preferences.system.ui_scale)<640)


_MAPPING_CHOICES={}


def _mapping_selection_key(st):
    return str((_current_mode(),tuple((m.as_pointer(),m.vis_job,m.special_mode,m.role,m.target_mode)
                                    for m in st.mode_keys)))


def _mapping_choices(self,context):
    model=_active_model();st=_state();profile=_model_profile(model) if model else ''
    rows=tuple((str(index),label,'Select '+label) for label,index in _ability_rows(st,_current_mode())
               if not mapping_disabled_reason(profile,[int(st.mode_keys[index].vis_job)],int(st.mode_keys[index].special_mode)))
    # Blender borrows enum string pointers; retain lists used by search popups.
    if not rows:rows=(('NONE','No available animations','Add an ability for this model first'),)
    return _MAPPING_CHOICES.setdefault(rows,rows)


def _draw_editor_ui(layout):
    st = _state()
    col = _active_top_drsmodel()
    if not col:
        box = layout.box()
        box.label(
            text="Select a model mesh to edit its settings.",
            icon="INFO",
        )
        return
    failure=_LOAD_FAILURES.get(_model_key(col))
    if failure and failure[0]==_blob_sig(col):
        layout.label(text='Animation settings unavailable.',icon='ERROR')
        layout.label(text='Reimport a working model copy.')
        layout.operator('drs.check_model',text='Check Model',icon='CHECKMARK')
        return
    if st.model_key and st.model_key!=_model_key(col):
        layout.label(text="Loading this model's animations…",icon='TIME')
        return
    if st.source_changed:
        layout.label(text='Saved settings changed.',icon='INFO')
        layout.label(text='Draft kept. Save applies it.')
        layout.label(text='Reset loads saved settings.')
    if not col.get(ANIM_BLOB_KEY) and not st.mode_keys:
        layout.label(text='This model has no Animation Set.',icon='INFO')
        layout.operator('drs.animset_reinit',text='Initialize Animation Set',icon='ADD')
        return

    from .ska_editor import draw_skin_tools
    scene = bpy.context.scene
    compact=_compact_editor(bpy.context)
    layout.prop(scene, 'sr_ska_debug_view',
                text='Debug View' if scene.sr_ska_debug_view else 'Artist View',
                icon='CONSOLE' if scene.sr_ska_debug_view else 'BRUSH_DATA', toggle=True)
    draw_skin_tools(layout, bpy.context)

    # Header bar
    hdr = layout.row(align=True)
    if not compact:
        hdr.label(text=("" if col else "No DRSModel selected"))
        hdr.operator("drs.animset_reinit", text="Init", icon="FILE_REFRESH")
        hdr.operator("drs.animset_clear_all", text="Remove All", icon="TRASH")
        hdr.separator()
    hdr.operator("drs.animset_save", text="Save", icon="CHECKMARK")
    hdr.operator("drs.animset_reload", text="Reset", icon="FILE_REFRESH")
    if compact:
        tools=layout.row(align=True)
        tools.operator('drs.animset_reinit',text='Initialize',icon='FILE_REFRESH')
        tools.operator('drs.animset_clear_all',text='Remove All',icon='TRASH')

    layout.separator()

    _draw_object_animation_help(layout,col)

    # Runtime unit motion is separate from Blender's clip preview.
    profile = _model_profile(col)
    if not profile or profile == 'UNIT' or scene.sr_ska_debug_view:
        basics = layout.box()
        if compact:
            basics.prop(st,'show_motion_settings',text='Motion Settings',
                        icon='TRIA_DOWN' if st.show_motion_settings else 'TRIA_RIGHT',emboss=False)
        else:basics.label(text="Basics", icon="ANIM_DATA")
        if not compact or st.show_motion_settings:
            row = basics.column(align=True) if compact else basics.row(align=True)
            row.prop(st, "default_walk_speed")
            row.prop(st, "default_run_speed")
            basics.prop(st, "mode_change_type")
            basics.prop(st, "align_to_terrain")
            basics.prop(st, 'show_flight_settings', text='Flight',
                        icon='TRIA_DOWN' if st.show_flight_settings else 'TRIA_RIGHT', emboss=False)
            if st.show_flight_settings:
                flight = basics.column(align=True)
                flight.prop(st, 'hovering_ground')
                if scene.sr_ska_debug_view:
                    flight.prop(st, 'timing_hovering_ground')
                flight.prop(st, 'fly_bank_scale')
                flight.prop(st, 'fly_accel_scale')
                flight.prop(st, 'fly_hit_scale')

    layout.separator()

    if _find_armature(col):
        ik_box = layout.box()
        ik_box.prop(st, "show_ik_settings", text="IK Limits",
                    icon='TRIA_DOWN' if st.show_ik_settings else 'TRIA_RIGHT', emboss=False)
        if st.show_ik_settings:
            ik_atlas_editor.draw(ik_box, bpy.context, st)

    # Mode + Ability list on left, Details on right
    if compact:
        left=layout.box();right=layout.column()
    else:
        split = layout.split(factor=0.42)
        left = split.column()
        right = split.column()

    # Mode switch (disabled if no model)
    rowm = left.row(align=True)
    rowm.enabled = bool(col)
    rowm.prop(st, "show_mode", text="Mode", expand=True)

    items=_ability_rows(st,_current_mode())

    # draw list
    if compact:
        group={i for i,_ in _phase_group(st,st.active_mode_key)} if 0<=st.active_mode_key<len(st.mode_keys) else set()
        label,index=next(((label,i) for label,i in items if i==st.active_mode_key or i in group),('Choose Animation…',-1))
        row=left.row(align=True)
        row.operator('drs.animset_choose_mapping',text=label,icon='VIEWZOOM')
        row.operator('drs.open_ability_picker',text='',icon='ADD')
        remove=row.row(align=True);remove.enabled=index>=0
        remove.operator('drs.modekey_remove',text='',icon='REMOVE').index=index
    for label, any_idx in ([] if compact else items):
        r = left.row(align=True)
        entry=st.mode_keys[any_idx]
        reason=mapping_disabled_reason(profile,[int(entry.vis_job)],int(entry.special_mode))
        select=r.row(align=True)
        select.enabled = not reason
        op = select.operator(
            "drs.animset_select_ability",
            text=label+(' (not used)' if reason else ''),
            depress=(st.active_mode_key == any_idx or
                     (0<=st.active_mode_key<len(st.mode_keys) and
                      any(i==any_idx for i,_ in _phase_group(st,st.active_mode_key)))),
        )
        op.index = any_idx
        r.operator("drs.modekey_remove", text="", icon="REMOVE").index = any_idx

    # --- Add Ability (current mode) ---
    if not compact:
        add_box = left.box()
        add_box.label(text=f"Add Ability to {_mode_label(_current_mode())}")
        row = add_box.row(align=True)
        row.operator("drs.open_ability_picker", text="Add Ability…", icon="PLUS")
        if not _available_abilities_for_mode(_current_mode()):
            add_box.label(text="All abilities for this mode are already present.", icon="CHECKMARK")

    # details for the selected representative
    if 0 <= st.active_mode_key < len(st.mode_keys):
        mk = st.mode_keys[st.active_mode_key]
        ab_name = _infer_ability_for_visjob(int(mk.vis_job), st)
        box = right.box()
        reason=mapping_disabled_reason(profile,[int(mk.vis_job)],int(mk.special_mode))
        if reason:
            right.label(text='Not used automatically by this model.',icon='INFO')
            box.enabled=False
        box.label(text=_display_ability(mk), icon="ACTION")
        if mk.artist_label:
            box.prop(mk, 'artist_label', text='Name')
            spec = _visjob_timing_spec(int(mk.vis_job), mk.role)
            if spec is None:
                spec = next((_visjob_timing_spec(int(item.vis_job), item.role)
                             for _, item in _phase_group(st, st.active_mode_key)
                             if _visjob_timing_spec(int(item.vis_job), item.role)), None)
            if spec:
                box.label(text=f"Game animation tag: {spec['tag_id']}")
                box.label(text='Use this tag in the game ability.')
        if mk.target_mode >= 0:
            box.label(
                text=f"ModeSwitch → {_mode_label(int(mk.target_mode))}",
                icon="SORT_DESC",
            )
        role = (mk.role or "").lower()

        phase_group=_phase_group(st,st.active_mode_key)
        if len(phase_group)>1:
            primary=phase_group[0][1]
            box.prop(primary,'phase_layout',expand=True)
            if primary.phase_layout=='SEPARATE':
                buttons=box.row(align=True)
                for phase_index,phase in phase_group:
                    role_name=phase.role.lower()
                    label=('Resolve' if 'resolve' in role_name else 'Cast' if 'cast' in role_name else
                           'Start' if role_name.endswith('start') else 'Loop' if role_name.endswith('loop') else 'End')
                    op=buttons.operator('drs.animset_select_ability',text=label,
                                        depress=phase_index==st.active_mode_key)
                    op.index=phase_index
                _draw_variant_editor(box,st.active_mode_key,mk,separate_phase=True)
                return

        # Cast detail (no resolve row)
        if "cast" in role:
            rowt = box.row(align=True)
            rowt.prop(mk, "cast_to_resolve", text="Cast→Resolve")
            btn = box.row(align=True)
            op = btn.operator("drs.animset_play_range", text="Play Cast", icon="PLAY")
            op.playback_mode = "ONCE"
            op.mode_key_index, op.start, op.end = (
                st.active_mode_key,
                0.0,
                mk.cast_to_resolve,
            )
            op = btn.operator(
                "drs.animset_play_range", text="Play Resolve", icon="PLAY"
            )
            op.playback_mode = "ONCE"
            resolve_index=next((i for i,m in phase_group if 'resolve' in _role_tokens(m.role)),st.active_mode_key)
            op.mode_key_index, op.start, op.end = (
                resolve_index,
                mk.cast_to_resolve,
                1.0,
            )

        # S/L/E shown ONCE with two timings and three play buttons
        comps = [
            (i2, m2)
            for i2, m2 in enumerate(st.mode_keys)
            if _infer_ability_for_visjob(int(m2.vis_job), st) == ab_name
            and m2.special_mode == mk.special_mode
        ]
        roles = {}
        for i2, m2 in comps:
            r2 = (m2.role or "").lower()
            key = (
                "start"
                if r2.endswith("start")
                else (
                    "loop"
                    if r2.endswith("loop")
                    else "end" if r2.endswith("end") else r2
                )
            )
            roles[key] = (i2, m2)

        start = roles.get("start")
        loop = roles.get("loop")
        end = roles.get("end")
        if start and loop:
            s_idx, s_mk = start
            l_idx, l_mk = loop

            rowt = box.row(align=True)
            rowt.prop(s_mk, "start_to_loop", text="Start.end")
            rowt.prop(s_mk, "loop_to_end", text="Loop.end")

            btn = box.row(align=True)
            op = btn.operator("drs.animset_play_range", text="Start", icon="PLAY")
            op.playback_mode = "ONCE"
            op.mode_key_index, op.start, op.end = s_idx, 0.0, s_mk.start_to_loop
            op = btn.operator("drs.animset_play_range", text="Loop", icon="PLAY")
            op.playback_mode = "LOOP"
            op.mode_key_index, op.start, op.end = (
                l_idx,
                s_mk.start_to_loop,
                s_mk.loop_to_end,
            )
            if end:
                e_idx, _ = end
                op = btn.operator("drs.animset_play_range", text="End", icon="PLAY")
                op.playback_mode = "ONCE"
                op.mode_key_index, op.start, op.end = e_idx, s_mk.loop_to_end, 1.0

        _draw_variant_editor(
            box,
            st.active_mode_key,
            mk,
            is_cast=("cast" in role and "resolve" not in role),
            is_sle=bool(start and loop),
        )


def _visjob_requires_marker(vis_job: int) -> bool:
    for _name, data in _iter_all_abilities().items():
        for c in data.get("components", []) or []:
            try:
                if int(c.get("vis_job_id", -1)) == int(vis_job) and bool(
                    c.get("requires_marker", False)
                ):
                    return True
            except Exception:  # pylint: disable=broad-exception-caught
                pass
    return False


def _marker_defaults_for_visjob(vis_job: int) -> dict:
    # combine first matching defaults; fall back to sane values
    for _name, data in _iter_all_abilities().items():
        for c in data.get("components", []) or []:
            try:
                if int(c.get("vis_job_id", -1)) == int(vis_job):
                    d = c.get("marker_defaults", {}) or {}
                    return {
                        "is_spawn_animation": int(d.get("is_spawn_animation", 0)),
                        "time": float(d.get("time", 0.0)),
                        "position": list(d.get("position", [0.0, 0.0, 0.0])),
                        "direction": list(d.get("direction", [0.0, 0.0, 0.0])),
                    }
            except Exception:  # pylint: disable=broad-exception-caught
                pass
    return {
        "is_spawn_animation": 0,
        "time": 0.0,
        "position": [0.0, 0.0, 0.0],
        "direction": [0.0, 0.0, 0.0],
    }


def _norm_ska_name(name: str) -> str:
    n = (name or "").strip()
    if not n:
        return ""
    return n if n.lower().endswith(".ska") else (n + ".ska")

# ---- Mode labeling (generic) ----
def _mode_label(m: int) -> str:
    return {
        0: "Base",
        1: "Mode 1",
        2: "Mode 2",
        3: "Mode 3",
    }.get(int(m), f"Mode {int(m)}")


def _available_modes_from_drs(col: bpy.types.Collection) -> set[int]:
    modes = set()
    try:
        ks = col.get("_drs_animset_keys")
        if isinstance(ks, (list, tuple)):
            for k in ks:
                modes.add(int(k.get("special_mode", 0)))
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    # include any editor-added empty modes
    try:
        extra = col.get("_drs_extra_modes", [])
        if isinstance(extra, (list, tuple)):
            modes |= {int(x) for x in extra}
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    return modes


def _available_modes() -> list[int]:
    st = _state()
    modes = {int(m.special_mode) for m in st.mode_keys}
    col = _active_top_drsmodel()
    if col:
        modes |= _available_modes_from_drs(col)
    if not modes:
        modes = {0}
    return sorted(modes)


def _mode_items(_self, _ctx):
    modes = sorted(_available_modes())  # your function that collects ints
    if not modes:
        modes = [0]
    # Important: identifiers are strings, but the Enum default is an INDEX (we set default=0 in the prop)
    return [(str(m), _mode_label(m), "", i) for i, m in enumerate(modes)]


def _current_mode() -> int:
    try:
        st = _state()
        v = getattr(st, "show_mode", "")
        return int(v) if v not in ("", None) else 0
    except Exception:  # pylint: disable=broad-exception-caught
        return 0


def _register_extra_mode(col: bpy.types.Collection, mode_val: int) -> None:
    """Expose a new empty mode in the UI even if no keys exist yet."""
    try:
        extra = col.get("_drs_extra_modes", [])
        if not isinstance(extra, list):
            extra = []
        if int(mode_val) not in extra:
            extra.append(int(mode_val))
        col["_drs_extra_modes"] = extra
    except Exception:  # pylint: disable=broad-exception-caught
        pass


def _parse_modeswitch_target(role: str, _cur_mode: int) -> int | None:
    r = (role or "").lower()
    if "modeswitch" not in r:
        return None
    # crude tokens
    # look for "..._to_<name>" pattern
    parts = r.split("_to_")
    if len(parts) >= 2:
        tail = parts[-1]
        # strip trailing digits like "..._turret1"
        base = "".join(ch for ch in tail if not ch.isdigit())
        base = base.strip("_")
    else:
        base = ""
    name_to_mode = {"base": 0, "special": 1, "rest": 2, "rest->base": 3}
    if base in name_to_mode:
        return name_to_mode[base]
    return None


def _redraw_ui():
    wm = bpy.context.window_manager
    for win in getattr(wm, "windows", []):
        scr = getattr(win, "screen", None)
        if not scr:
            continue
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# --- Action span in frames (normalized mapping) -----------------------------
def _action_span_frames(act: bpy.types.Action) -> int:
    # Prefer explicit frame length from importer; else use action range
    try:
        v = act.get("frame_length", None)
        if v is not None:
            return int(round(float(v)))
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    f0, f1 = act.frame_range
    return int(max(1, round(f1 - f0)))


def _scene_effective_fps(scene: bpy.types.Scene | None = None) -> float:
    scene = scene or bpy.context.scene
    if not scene:
        return 30.0

    fps = float(getattr(scene.render, "fps", 30) or 30.0)
    fps_base = float(getattr(scene.render, "fps_base", 1.0) or 1.0)
    if fps_base <= 1e-8:
        fps_base = 1.0

    effective = fps / fps_base
    return effective if effective > 1e-6 else 30.0


def _action_effective_fps(act: bpy.types.Action | None) -> float:
    if act:
        try:
            v = act.get("original_fps", None)
            if v is not None:
                fps = float(v)
                if fps > 1e-6:
                    return fps
        except Exception:
            pass
    return _scene_effective_fps()


def _set_scene_effective_fps(scene: bpy.types.Scene, effective_fps: float) -> None:
    eff = max(1e-6, float(effective_fps or 0.0))
    target_fps = max(1, min(120, int(round(eff))))
    fps_base = target_fps / eff
    fps_base = max(0.1, min(100.0, float(fps_base)))

    scene.render.fps = target_fps
    scene.render.fps_base = fps_base


# --- Marker objects management ----------------------------------------------
_DRS_MARKERS_NAME = "DRSMarkers"


def _get_or_create_marker_collection(
    parent: bpy.types.Collection,
) -> bpy.types.Collection:
    coll = next((c for c in parent.children if c.get('_sr_marker_helpers') or c.name==_DRS_MARKERS_NAME), None)
    if coll:
        return coll
    coll = bpy.data.collections.new(_DRS_MARKERS_NAME)
    coll['_sr_marker_helpers'] = True
    parent.children.link(coll)
    return coll


def _marker_object_name(vis_job: int, ska: str) -> str:
    base = os.path.basename(ska) if ska else ""
    return f"MK_{int(vis_job)}_{base}"


def _ensure_marker_object(
    parent: bpy.types.Collection, vis_job: int, ska: str
) -> bpy.types.Object:
    mcol = _get_or_create_marker_collection(parent)
    from sr_impex.blender.model_size import helper
    placement_parent=helper(parent) or find_game_orientation(parent)
    name = _marker_object_name(vis_job, ska)
    # reuse if exists
    key = f"{int(vis_job)}|{ska}"
    for o in mcol.objects:
        if o.get('drs_marker_key') == key:
            o.parent = placement_parent
            o.matrix_parent_inverse = Matrix.Identity(4)
            return o
    # create empty arrow
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = "SINGLE_ARROW"
    o.empty_display_size = 0.25
    o.show_name = True
    o.show_in_front = True
    # Find the GameOrientation Object if present and parent to it
    o.parent = placement_parent
    o.matrix_parent_inverse = Matrix.Identity(4)
    # custom prop for easy lookup
    o["drs_marker_key"] = key
    mcol.objects.link(o)
    o.hide_set(True)
    return o


def _hide_all_markers(parent: bpy.types.Collection):
    mcol = next((c for c in parent.children if c.get('_sr_marker_helpers') or c.name==_DRS_MARKERS_NAME), None)
    if not mcol:
        return
    for o in mcol.objects:
        try:
            o.hide_set(True)
        except Exception:
            pass


def _align_arrow_to_dir(obj: bpy.types.Object, direction: Vector):
    # Blender SINGLE_ARROW points along local +Z. Zero has no invented heading.
    d = Vector(direction)
    obj['_sr_marker_direction_length'] = float(d.length)
    obj.empty_display_type = 'SINGLE_ARROW' if d.length > 1e-8 else 'SPHERE'
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = d.to_track_quat('Z', 'Y') if d.length > 1e-8 else Quaternion()


def _show_marker(parent: bpy.types.Collection, vis_job: int, ska: str, pos, direction):
    obj = _ensure_marker_object(parent, vis_job, ska)
    obj.location = Vector(pos or (0.0, 0.0, 0.0))
    _align_arrow_to_dir(obj, Vector(direction or (0.0, 0.0, 1.0)))
    obj.hide_set(False)
    return obj


# Build/refresh all marker objects from current state (hidden by default)
def _sync_marker_objects_from_state(used_actions: set[str] = None):
    col = _active_top_drsmodel()
    if not col:
        return
    if used_actions is None or not used_actions or len(used_actions) == 0:
        return
    st = _state()
    _hide_all_markers(col)
    for mk in st.mode_keys:
        vj = int(mk.vis_job) if mk.vis_job else 0
        for v in mk.variants:
            if not getattr(v, "marker_has", False):
                continue
            ska = (
                v.raw_ska
                or _norm_ska_name(v.file if v.file and v.file != "NONE" else "")
            ).strip()
            if not ska:
                continue
            # Check if this variant's ska is used in the current model action set
            for trimmed_action_name in used_actions:
                if not trimmed_action_name in ska:
                    continue

            _ensure_marker_object(col, vj, ska)


# ---- Ability inventory helpers ---------------------------------------------


# Build a flat abilities map from abilities.py
def _all_abilities_map():
    d = {}
    d.update(must_have_abilities)
    d.update(situational_abilities)
    d.update(additional_abilities)
    return d


# Search items for the CURRENT mode (dynamic int)
def _ability_items_for_current_mode():
    names = list(_available_abilities_for_mode(_current_mode()))
    ab_map = _all_abilities_map()
    out = []
    for name in sorted(names, key=str.lower):
        desc = (ab_map.get(name, {}).get("description") or "").strip()
        label = f"{name} - {desc}" if desc else name
        out.append((name, label, desc))
    return out


# Stable items callback Blender can always find
def _ability_items_cb(self, _ctx):
    try:
        return _ability_items_for_current_mode()
    except Exception:
        return []


def _ability_catalog():
    return {
        **{k: ("Must-have", v) for k, v in must_have_abilities.items()},
        **{k: ("Situational", v) for k, v in situational_abilities.items()},
        **{k: ("Additional", v) for k, v in additional_abilities.items()},
    }



def _fill_picker_items(self_items, mode: int, query: str = ""):
    """
    Populate AbilityPickItemPG collection for current mode.
    Only shows abilities not yet added to this mode (uses your _available_abilities_for_mode).
    """
    self_items.clear()
    names = list(_available_abilities_for_mode(mode))
    debug = bool(getattr(bpy.context.scene, 'sr_ska_debug_view', False))
    if not debug:
        names = [name for name in names if name in _BASIC_PICKER_NAMES]
    catalog = _ability_catalog()
    q = (query or "").lower().strip()
    for name in sorted(names, key=str.lower):
        cat, data = catalog.get(name, ("", {}))
        desc = (data.get("description") or "").strip()
        if q and (q not in name.lower()) and (q not in desc.lower()):
            continue
        it = self_items.add()
        it.name = name
        it.display_name = _FRIENDLY_NAMES.get(name, name)
        reason=_ability_disabled_reason(name,mode)
        it.description = reason or desc
        it.category = cat
        it.available = not reason
        it.selected = False
    if not debug:
        for name in _GENERIC_SLOTS:
            if q and q not in name.lower():continue
            candidate = _generic_slot_candidate(name, mode)
            it = self_items.add();it.name = name;it.category = 'Ability'
            it.display_name = name
            it.description = ('Assign the shown animation tag in the game ability' if candidate else
                              'No compatible free slot for this model')
            it.available = candidate is not None;it.selected = False


def _normalize_role_match(role: str) -> str:
    # "CastGround" / "CastAir" should match "Cast"
    r = (role or "").strip()
    if "Cast" in r:
        return "Cast"
    return r


def _visjob_timing_spec(vis_job: int, role: str) -> dict | None:
    ab_name = _infer_ability_for_visjob(int(vis_job))
    ab = _all_abilities_map().get(ab_name) or {}
    links = ab.get("timings", []) or []
    r_norm = _normalize_role_match(role)
    for t in links:
        roles = [
            (_normalize_role_match(x) or "") for x in (t.get("links_to_roles") or [])
        ]
        if r_norm and r_norm in roles:
            return {
                "animation_type": str(
                    t.get("animation_type", "") or ""
                ),  # string like "Melee"
                "tag_id": int(t.get("tag_id", 0) or 0),
                "is_enter_mode": int(t.get("is_enter_mode", 0) or 0),
            }
    return None


# ---------------------------------------------------------------------------
# Blob I/O
# ---------------------------------------------------------------------------

ANIM_BLOB_KEY = "AnimationSetJSON"


def _empty_blob() -> Dict:
    return {
        **BASIC_DEFAULTS,
        "mode_keys": [],
        "marker_sets": [],
        "timings": [],
    }


def _read_blob(col: bpy.types.Collection) -> Dict:
    data = col.get(ANIM_BLOB_KEY)
    if not data:
        return _empty_blob()
    try:
        b = json.loads(data)
        b.setdefault("mode_keys", [])
        b.setdefault("marker_sets", [])
        b.setdefault("timings", [])
        return b
    except Exception:  # pylint: disable=broad-exception-caught
        return _empty_blob()


def _write_blob(col: bpy.types.Collection, blob: Dict) -> None:
    col[ANIM_BLOB_KEY] = json.dumps(blob, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

_last = {"col_name": None, "blob_sig": None}
_MODEL_DRAFTS={}
_LOAD_FAILURES={}


def _model_key(col):
    return str(col.session_uid)


def _snapshot_editor(group):
    result={}
    for prop in group.bl_rna.properties:
        if prop.identifier=='rna_type' or prop.is_readonly and prop.type!='COLLECTION':continue
        value=getattr(group,prop.identifier)
        if prop.type=='COLLECTION':result[prop.identifier]=[_snapshot_editor(item) for item in value]
        elif prop.type in {'BOOLEAN','INT','FLOAT','STRING','ENUM'}:
            result[prop.identifier]=list(value) if getattr(prop,'is_array',False) else value
    return result


def _restore_editor(group,record):
    # Collections precede enum fields whose choices depend on those entries.
    for name,value in record.items():
        prop=group.bl_rna.properties.get(name)
        if prop and prop.type=='COLLECTION':
            collection=getattr(group,name);collection.clear()
            for item in value:_restore_editor(collection.add(),item)
    for name,value in record.items():
        prop=group.bl_rna.properties.get(name)
        if not prop or prop.type=='COLLECTION':continue
        if prop.type=='ENUM' and name=='file' and value!='NONE' and bpy.data.actions.get(value) is None:
            value='NONE' # raw_ska/source records retain the external clip reference.
        setattr(group,name,value)


def _editor_loaded(col, saved=True):
    st=_state();st.model_key=_model_key(col);st.source_signature=_blob_sig(col) or ''
    st.source_changed=False
    if saved:st.saved_edit_signature=_edit_signature(_snapshot_editor(st))
    _MODEL_DRAFTS.pop(st.model_key,None)
    _LOAD_FAILURES.pop(st.model_key,None)
    _last['col_name']=col.name


def _edit_signature(record):
    ignored={'model_key','source_signature','source_changed','saved_edit_signature',
             'represented_timings','selected_marker','ability_name','used_fps',
             'timing_has','timing_type','timing_tag_id','timing_is_enter',
             'timing_variant_index','timing_marker_id'}
    def content(value):
        if isinstance(value,dict):return {k:content(v) for k,v in value.items()
            if k not in ignored and not k.startswith(('show_','active_'))}
        if isinstance(value,list):return [content(v) for v in value]
        return value
    return hashlib.sha256(json.dumps(content(record),sort_keys=True).encode('utf8')).hexdigest()


def pending_export_changes(col):
    if not hasattr(bpy.context.window_manager,'drs_anim_state'):return False
    st=_state();key=_model_key(col)
    record=_snapshot_editor(st) if st.model_key==key else _MODEL_DRAFTS.get(key)
    return bool(record and (record.get('source_changed') or record.get('source_signature')!=(_blob_sig(col) or '') or
        _edit_signature(record)!=record.get('saved_edit_signature')))


def _transactional_editor_read(function):
    @wraps(function)
    def read(*args,**kwargs):
        before=_snapshot_editor(_state())
        try:return function(*args,**kwargs)
        except Exception:
            _restore_editor(_state(),before)
            raise
    return read


@bpy.app.handlers.persistent
def _clear_editor_drafts(_dummy):
    _MODEL_DRAFTS.clear();_LOAD_FAILURES.clear();_last['col_name']=None
    if hasattr(bpy.context.window_manager,'drs_anim_state'):
        _state().model_key='';_state().source_changed=False


def _active_top_drsmodel(context=None):
    from sr_impex.utilities.artist_context import find_model
    return find_model(context or bpy.context)


def _blob_sig(col: bpy.types.Collection) -> str | None:
    data = col.get(ANIM_BLOB_KEY, "")
    return (
        hashlib.sha1(data.encode("utf-8")).hexdigest()
        if isinstance(data, str)
        else None
    )


def _poll_editor_refresh():
    """Keep per-model drafts; never write saved model data while switching."""
    if bpy.app.is_job_running('RENDER'):return .5
    col=None
    try:
        col = _active_top_drsmodel()
        if col is None:return .5
        st=_state();key=_model_key(col)
        if st.model_key==key:return .5
        if key in _LOAD_FAILURES and _LOAD_FAILURES[key][0]==_blob_sig(col):return .5
        live={_model_key(item) for item in bpy.data.collections}
        for stale in set(_MODEL_DRAFTS)-live:_MODEL_DRAFTS.pop(stale,None)
        for stale in set(_LOAD_FAILURES)-live:_LOAD_FAILURES.pop(stale,None)
        draft=_MODEL_DRAFTS.get(key)
        if draft is None:_refresh_state_from_blob(col)
        else:
            if st.model_key in live:_MODEL_DRAFTS[st.model_key]=_snapshot_editor(st)
            @_without_property_updates
            def restore():_restore_editor(st,draft)
            restore()
            st.source_changed=st.source_signature!=(_blob_sig(col) or '')
            _last['col_name']=col.name
    except (AttributeError,ReferenceError,RuntimeError,TypeError,ValueError) as exc:
        if col is not None:_LOAD_FAILURES[_model_key(col)]=(_blob_sig(col),str(exc))
        print(f'SR Animation Set selection refresh failed: {exc}')
    return 0.5


_SLE_PROPAGATION_GUARD = False


def _is_sle_role(role: str) -> bool:
    r = (role or "").lower()
    if "modechannel" in r:
        return False
    return r.endswith("start") or r.endswith("loop") or r.endswith("end")


def _is_cast_resolve_role(role: str) -> bool:
    tokens = _role_tokens(role)
    return "cast" in tokens or "resolve" in tokens


def _role_tokens(role: str) -> set[str]:
    """Split role names into lowercase semantic tokens (supports CamelCase, snake_case, kebab-case)."""
    raw = (role or "").strip()
    if not raw:
        return set()

    # Convert separators to spaces and split camel-case boundaries
    spaced = re.sub(r"[_\-]+", " ", raw)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", spaced)
    tokens = re.findall(r"[A-Za-z0-9]+", spaced)
    return {t.lower() for t in tokens}


def _cast_resolve_channel(role: str) -> str:
    tokens = _role_tokens(role)
    if "air" in tokens:
        return "air"
    if "ground" in tokens:
        return "ground"
    return "neutral"


def _find_variant_owner(st, variant: bpy.types.PropertyGroup) -> tuple[int, int] | None:
    """Return (mode_key_index, variant_index) for a variant PropertyGroup."""
    try:
        vptr = variant.as_pointer()
    except Exception:
        vptr = None
    for mk_i, mk in enumerate(getattr(st, "mode_keys", []) or []):
        for v_i, v in enumerate(getattr(mk, "variants", []) or []):
            try:
                if vptr is not None and v.as_pointer() == vptr:
                    return mk_i, v_i
            except Exception:
                continue
    return None


def _phase_group(st,index):
    """Return the matching Cast/Resolve or Start/Loop/End jobs in phase order."""
    source=st.mode_keys[index]
    # Unknown IDs are distinct jobs: never infer a phase relationship from
    # a shared placeholder label or unverified imported role text.
    if int(source.vis_job) not in VIS_JOB_MAP:return [(index,source)]
    cast=_is_cast_resolve_role(source.role)
    if not cast and not _is_sle_role(source.role):return [(index,source)]
    ability=_infer_ability_for_visjob(int(source.vis_job),st)
    group=[]
    for i,mk in enumerate(st.mode_keys):
        if mk.special_mode!=source.special_mode or _infer_ability_for_visjob(int(mk.vis_job),st)!=ability:continue
        if cast:
            if not _is_cast_resolve_role(mk.role):continue
            if (_cast_resolve_channel(mk.role)=='air')!=(_cast_resolve_channel(source.role)=='air'):continue
            order=1 if 'resolve' in _role_tokens(mk.role) else 0
        else:
            if not _is_sle_role(mk.role):continue
            role=mk.role.lower();order=0 if role.endswith('start') else 1 if role.endswith('loop') else 2
        group.append((order,i,mk))
    return [(i,mk) for _,i,mk in sorted(group,key=lambda r:r[:2])]


def _variant_filename(variant):
    return _norm_ska_name(variant.file if variant.file and variant.file!='NONE' else variant.raw_ska)


def _phase_signature(st,index,variant_index):
    return json.dumps([(int(m.vis_job),_variant_filename(m.variants[variant_index]),
                        float(m.variants[variant_index].start),float(m.variants[variant_index].end),
                        _clip_seconds(m.variants[variant_index]))
                       for _,m in _timing_phase_group(st,index) if variant_index<len(m.variants)])


def _timing_phase_group(st,index):
    from sr_impex.utilities.animation_authoring import job_order
    group=_phase_group(st,index)
    if any(not m.variants for _,m in group):return group
    ranges=[(m.variants[0].start,m.variants[0].end) for _,m in group]
    return [group[i] for i in job_order(ranges)]


def _clip_seconds(variant):
    action=bpy.data.actions.get(variant.file) if variant.file!='NONE' else None
    return _action_span_frames(action)/_action_effective_fps(action) if action else None


def _current_markers(variant):
    if variant.markers_empty:return []
    source=json.loads(variant.source_marker) if variant.source_marker else {}
    markers=deepcopy(source.get('markers',[]))
    marker=markers[0] if markers else {}
    marker_class=int(marker.get('is_spawn_animation',int(variant.marker_is_spawn)))
    if bool(marker_class)!=variant.marker_is_spawn:marker_class=int(variant.marker_is_spawn)
    marker.update(is_spawn_animation=marker_class,time=float(variant.marker_time),
                  position=list(variant.marker_pos),direction=list(variant.marker_dir))
    return [marker,*markers[1:]] if variant.marker_has else markers


def _selected_marker(variant):
    markers=_current_markers(variant)
    return markers[min(variant.selected_marker,len(markers)-1)] if markers else None


def _authored_timing_events(st,index,vi,markers):
    """Keep untouched native arrays; regenerate explicit authoring edits only."""
    from sr_impex.utilities.animation_authoring import milliseconds,marker_timings,job_timings
    mk=st.mode_keys[index];variant=mk.variants[vi]
    source=json.loads(variant.source_timing) if variant.source_timing else {}
    if variant.manual_timings:return deepcopy(source.get('timings',[]))
    if _visjob_requires_marker(int(mk.vis_job)):
        old=json.loads(variant.source_marker).get('markers',[]) if variant.source_marker else []
        changed=variant.events_edited or old!=markers or not source
        if not changed:return None
        seconds=_clip_seconds(variant)
        duration=milliseconds(seconds) if seconds is not None else int(variant.resolve_ms)
        if duration<=0:return None
        marker_class=1 if int(mk.vis_job)==3 else 0
        return marker_timings(markers,duration,int(variant.timing_marker_id or animation_file_crc(_variant_filename(variant))),marker_class)
    group=_timing_phase_group(st,index)
    if len(group)<2:return None
    # An imported mapping may intentionally have no timing record and its
    # external Actions may not be loaded. Only a new mapping or a phase edit
    # should trigger generation; otherwise preserve the missing source record.
    changed=not variant.source_phase or variant.source_phase!=_phase_signature(st,index,vi)
    if not changed:return None
    segments=[]
    for _,phase in group:
        if vi>=len(phase.variants):raise ValueError('Assign a matching variant to every animation phase')
        entry=phase.variants[vi];name=_variant_filename(entry)
        if not name:return None
        duration=_clip_seconds(entry)
        if duration is None:raise ValueError('Import the phase Actions before changing their gameplay timing')
        if entry.end<entry.start:raise ValueError('Animation range end must be at or after its start')
        segments.append((milliseconds(duration*(entry.end-entry.start)),animation_file_crc(name)))
    return job_timings(segments)


@_without_property_updates
def _apply_shared_ranges(st,index):
    group=_phase_group(st,index)
    if len(group)<2 or st.mode_keys[index].phase_layout!='SHARED':return
    primary=group[0][1]
    if _is_cast_resolve_role(primary.role):
        split=primary.cast_to_resolve;ranges=((0.,split),(split,1.))
    else:
        a=min(primary.start_to_loop,primary.loop_to_end)
        b=max(primary.start_to_loop,primary.loop_to_end)
        ranges=((0.,a),(a,b),(b,1.))
    for (_,mk),(start,end) in zip(group,ranges):
        for variant in mk.variants:variant.start=start;variant.end=end


def _on_phase_layout_changed(self,_context):
    if _ANIMSET_LOADING:return
    st=_state();index=next((i for i,m in enumerate(st.mode_keys) if m==self),None)
    if index is None:return
    layout=self.phase_layout
    @_without_property_updates
    def apply():
        group=_phase_group(st,index)
        for _,mk in group:mk.phase_layout=layout
        if layout=='SEPARATE':
            for _,mk in group:
                for v in mk.variants:v.start=0.;v.end=1.
        else:
            primary=group[0][1]
            for vi,v in enumerate(primary.variants):
                for _,mk in group[1:]:
                    while len(mk.variants)<=vi:mk.variants.add()
                    target=mk.variants[vi];target.file=v.file;target.raw_ska=v.raw_ska;target.weight=v.weight
            _apply_shared_ranges(st,group[0][0])
    apply();_recompute_all_timing_values(st)


def _on_phase_split_changed(self,_context):
    if _ANIMSET_LOADING:return
    st=_state();index=next((i for i,m in enumerate(st.mode_keys) if m==self),None)
    if index is not None:_apply_shared_ranges(st,index);_recompute_all_timing_values(st)


@_without_property_updates
def _propagate_sle_variant_file(st, src_mk_index: int, src_variant_index: int, new_file: str) -> None:
    """For a Start/Loop/End group, keep the variant's action file in sync across all three ModeKeys."""
    if not 0 <= src_mk_index < len(st.mode_keys):
        return
    src_mk = st.mode_keys[src_mk_index]
    if src_mk.phase_layout!='SHARED':return
    if not _is_sle_role(getattr(src_mk, "role", "")):
        return

    try:
        ab_name = _infer_ability_for_visjob(int(src_mk.vis_job), st)
    except Exception:
        ab_name = ""
    sp = int(getattr(src_mk, "special_mode", 0))

    # Gather all S/L/E modekeys in this group
    targets: list[ModeKeyPG] = []
    for mk in st.mode_keys:
        if int(getattr(mk, "special_mode", 0)) != sp:
            continue
        if not _is_sle_role(getattr(mk, "role", "")):
            continue
        try:
            if _infer_ability_for_visjob(int(mk.vis_job), st) != ab_name:
                continue
        except Exception:
            continue
        targets.append(mk)

    if not targets:
        return

    # Ensure target has the requested variant index and set its file.
    # Start/Loop/End segments are ranges on the same action, so they should share the same file.
    raw_ska = _norm_ska_name(new_file) if new_file and new_file != "NONE" else ""
    weight=src_mk.variants[src_variant_index].weight
    for mk in targets:
        try:
            if int(getattr(mk, "active_variant", 0)) != int(src_variant_index):
                mk.active_variant = int(src_variant_index)
        except Exception:
            pass
        while len(mk.variants) <= src_variant_index:
            v = mk.variants.add()
            v.weight = 100
            v.start = 0.0
            v.end = 1.0
            v.allows_ik = True
            v.force_no_blend = False
            v.file = "NONE"
            v.raw_ska = ""

        v = mk.variants[src_variant_index]
        v.weight=weight
        if (v.file or "") != (new_file or ""):
            v.file = new_file
        if raw_ska and (getattr(v, "raw_ska", "") != raw_ska):
            v.raw_ska = raw_ska


@_without_property_updates
def _propagate_cast_resolve_variant_file(st, src_mk_index: int, src_variant_index: int, new_file: str) -> None:
    """For Cast/Resolve groups, keep the variant's action file in sync for the matching pair."""
    if not 0 <= src_mk_index < len(st.mode_keys):
        return

    src_mk = st.mode_keys[src_mk_index]
    if src_mk.phase_layout!='SHARED':return
    src_role = getattr(src_mk, "role", "")
    if not _is_cast_resolve_role(src_role):
        return

    try:
        ab_name = _infer_ability_for_visjob(int(src_mk.vis_job), st)
    except Exception:
        ab_name = ""
    sp = int(getattr(src_mk, "special_mode", 0))
    src_channel = _cast_resolve_channel(src_role)

    targets: list[ModeKeyPG] = []
    for mk in st.mode_keys:
        if int(getattr(mk, "special_mode", 0)) != sp:
            continue
        role = getattr(mk, "role", "")
        if not _is_cast_resolve_role(role):
            continue
        try:
            if _infer_ability_for_visjob(int(mk.vis_job), st) != ab_name:
                continue
        except Exception:
            continue

        channel = _cast_resolve_channel(role)
        if src_channel == "air" and channel != "air":
            continue
        if src_channel in {"ground", "neutral"} and channel == "air":
            continue
        targets.append(mk)

    if not targets:
        return

    raw_ska = _norm_ska_name(new_file) if new_file and new_file != "NONE" else ""
    weight=src_mk.variants[src_variant_index].weight
    for mk in targets:
        try:
            if int(getattr(mk, "active_variant", 0)) != int(src_variant_index):
                mk.active_variant = int(src_variant_index)
        except Exception:
            pass

        while len(mk.variants) <= src_variant_index:
            v = mk.variants.add()
            v.weight = 100
            v.start = 0.0
            v.end = 1.0
            v.allows_ik = True
            v.force_no_blend = False
            v.file = "NONE"
            v.raw_ska = ""

        v = mk.variants[src_variant_index]
        v.weight=weight
        if (v.file or "") != (new_file or ""):
            v.file = new_file
        if raw_ska and (getattr(v, "raw_ska", "") != raw_ska):
            v.raw_ska = raw_ska


def _on_variant_file_changed(self, _context):
    """When editing a Loop Set, keep Start/Loop/End action assignment in sync."""
    if _ANIMSET_LOADING:
        return
    global _SLE_PROPAGATION_GUARD  # pylint: disable=global-statement
    if _SLE_PROPAGATION_GUARD:
        return

    # Defer to timer to avoid touching lots of datablocks inside update callback
    new_file = (getattr(self, "file", "") or "").strip()
    self.raw_ska=_norm_ska_name(new_file) if new_file and new_file!='NONE' else ''

    def _apply():
        global _SLE_PROPAGATION_GUARD  # pylint: disable=global-statement
        try:
            _SLE_PROPAGATION_GUARD = True
            st = _state()
            owner = _find_variant_owner(st, self)
            if owner is None:
                return None
            mk_i, v_i = owner
            _propagate_sle_variant_file(st, mk_i, v_i, new_file)
            _propagate_cast_resolve_variant_file(st, mk_i, v_i, new_file)
            _apply_shared_ranges(st,mk_i)
            _recompute_all_timing_values(st)
            _redraw_ui()
        except Exception:
            pass
        finally:
            _SLE_PROPAGATION_GUARD = False
        return None

    try:
        bpy.app.timers.register(_apply, first_interval=0.0)
    except Exception:
        # best-effort: if timers aren't available, do nothing (avoid crashes)
        return


def _recompute_timing_for_variant(st, mk_index: int, variant_index: int) -> None:
    if not 0 <= mk_index < len(st.mode_keys):
        return
    mk = st.mode_keys[mk_index]
    if not 0 <= variant_index < len(mk.variants):
        return

    try:
        vj = int(mk.vis_job)
    except Exception:
        vj = 0

    spec = _visjob_timing_spec(vj, mk.role or "")
    if not spec:
        return

    v = mk.variants[variant_index]
    if v.manual_timings:return
    if (v.source_phase and not v.source_timing and not v.events_edited and
            v.source_phase==_phase_signature(st,mk_index,variant_index)):
        # An imported job without a timing record is not an invitation to
        # synthesize a zero-duration record merely by opening and saving it.
        return
    v.timing_has = True
    v.timing_type = str(spec["animation_type"])
    v.timing_tag_id = int(spec["tag_id"])
    v.timing_is_enter = int(mk.special_mode)
    v.timing_variant_index = int(variant_index)

    act_name = (v.file or "").strip()
    act = bpy.data.actions.get(act_name) if act_name and act_name != "NONE" else None
    fps = _action_effective_fps(act)
    v.used_fps = float(fps)
    if not _visjob_requires_marker(vj) and len(_phase_group(st,mk_index))>1:
        try:events=_authored_timing_events(st,mk_index,variant_index,[])
        except ValueError:return
        if events:
            v.timing_cast_ms=events[0]['cast_ms'];v.resolve_ms=events[0]['resolve_ms']
        return
    resolve_ms = 0
    if act:
        resolve_ms = int(round((_action_span_frames(act) / fps) * 1000.0))

    v.resolve_ms = int(resolve_ms)

    if getattr(v, "marker_has", False):
        frac = float(getattr(v, "marker_time", 0.0) or 0.0)
    else:
        frac = float(getattr(mk, "cast_to_resolve", 0.0) or 0.0)
    frac = max(0.0, min(1.0, frac))
    v.timing_cast_ms = int(round(resolve_ms * frac))


def _recompute_all_timing_values(st) -> None:
    for mk_i, mk in enumerate(st.mode_keys):
        for v_i in range(len(mk.variants)):
            _recompute_timing_for_variant(st, mk_i, v_i)


def _on_variant_marker_time_changed(self, _context):
    if _ANIMSET_LOADING:
        return
    def _apply():
        try:
            st = _state()
            owner = _find_variant_owner(st, self)
            if owner is None:
                return None
            mk_i, v_i = owner
            _recompute_timing_for_variant(st, mk_i, v_i)
            _redraw_ui()
        except Exception:
            pass
        return None

    try:
        bpy.app.timers.register(_apply, first_interval=0.0)
    except Exception:
        return


def _on_variant_weight_changed(self,_context):
    if _ANIMSET_LOADING or not _variant_filename(self):return
    st=_state();owner=_find_variant_owner(st,self)
    if owner is None:return
    index,vi=owner
    @_without_property_updates
    def apply():
        for _,mk in _phase_group(st,index):
            if vi<len(mk.variants):mk.variants[vi].weight=self.weight
    apply()


class AnimVariantPG(bpy.types.PropertyGroup):
    show_clip_settings: BoolProperty(name="Clip Settings", default=True, options={'SKIP_SAVE'})
    show_ska_advanced: BoolProperty(name="Advanced SKA Data", default=False, options={'SKIP_SAVE'})
    weight: IntProperty(name="Weight", default=100, min=0, max=100,update=_on_variant_weight_changed,
        description="Engine percentage chance, not a relative weight. Keep assigned variants at a total of 100%; a smaller total can select no animation")  # type: ignore
    start: FloatProperty(name="Start", default=0.0, min=0.0, max=1.0)  # type: ignore
    end: FloatProperty(name="End", default=1.0, min=0.0, max=1.0)  # type: ignore
    allows_ik: BoolProperty(name="Allows IK", default=True,
        description="Allow the game's procedural IK during this animation; does not enable a Blender IK solver")  # type: ignore
    force_no_blend: BoolProperty(name="Force No Blend", default=False,
        description="Request this animation without normal pose blending; keep disabled for ordinary transitions")  # type: ignore
    file: EnumProperty(name="Action", items=_actions_enum, update=_on_variant_file_changed)  # type: ignore
    raw_ska: StringProperty(default="", options={"HIDDEN"})  # type: ignore
    # --- marker fields (attached per-variant) ---
    source_marker: StringProperty(default="", options={"HIDDEN"})
    source_timing: StringProperty(default="", options={"HIDDEN"})
    source_phase: StringProperty(default='',options={'HIDDEN'})
    events_edited: BoolProperty(default=False,options={'HIDDEN'})
    manual_timings: BoolProperty(default=False,options={'HIDDEN'})
    markers_empty:BoolProperty(default=False,options={'HIDDEN'})
    selected_marker:IntProperty(default=0,min=0,options={'HIDDEN'})
    marker_has: BoolProperty(name="Has Marker", default=False, options={"HIDDEN"})  # type: ignore
    marker_is_spawn: BoolProperty(name="Is Spawn Animation", default=False)  # type: ignore
    marker_time: FloatProperty(name="Time (0..1)", default=0.0, min=0.0, max=1.0, precision=3, update=_on_variant_marker_time_changed)  # type: ignore
    marker_pos: FloatVectorProperty(name="Position", size=3, default=(0.0, 0.0, 0.0), subtype="TRANSLATION",
        description="Stored marker position in model coordinates; the engine timing generator uses Direction, not this position")  # type: ignore
    marker_dir: FloatVectorProperty(name="Direction", size=3, default=(0.0, 0.0, 0.0), subtype="DIRECTION",
        description="Model-local melee hit direction; can steer gameplay pushback and visual reactions. Zero uses the attacker-to-target fallback for pushback. Rotate the marker and Save Placement")  # type: ignore
    # --- timing fields (attached per-variant) ---
    timing_has: BoolProperty(name="Has Timing", default=False, options={"HIDDEN"})  # type: ignore
    timing_type: StringProperty(name="Type", default="", options={"HIDDEN"})  # type: ignore  # CHANGED
    timing_tag_id: IntProperty(name="Tag ID", default=0, options={"HIDDEN"})  # type: ignore
    timing_is_enter: IntProperty(name="Is Enter Mode", default=0, options={"HIDDEN"})  # type: ignore
    timing_variant_index: IntProperty(name="VariantIndex", default=0, options={"HIDDEN"})  # type: ignore
    timing_cast_ms: IntProperty(name="Cast (ms)", default=0)  # type: ignore
    resolve_ms: IntProperty(name="Duration (ms)", default=0)  # type: ignore
    used_fps: FloatProperty(name="Used FPS", default=0.0, precision=4)  # type: ignore
    timing_marker_id: StringProperty(name="MarkerID", default="")  # type: ignore  # CHANGED
    timing_dir: FloatVectorProperty(name="Direction", size=3, default=(0.0, 0.0, 1.0), subtype="DIRECTION")  # type: ignore


def _update_cast_to_resolve(self, _ctx):
    _on_phase_split_changed(self,_ctx)


class ModeKeyPG(bpy.types.PropertyGroup):
    phase_layout:EnumProperty(name='Clips',default='SHARED',
        items=[('SHARED','One Clip','Use consecutive ranges of one animation'),
               ('SEPARATE','Separate Clips','Assign a separate animation and range to each phase')],
        update=_on_phase_layout_changed)
    # Editor state is transient (WindowManager); the source blob stores the
    # integer. Keep it as a string here so any valid imported uint16 ID survives
    # even when no authoring-catalog label exists for it yet.
    vis_job: StringProperty(name="VisJob", default="0", options={'HIDDEN'})  # type: ignore
    ability_name: StringProperty(name="Ability", default="")  # type: ignore
    artist_label: StringProperty(name="Name", default="",
        description="Name for this model's animation entry; the game still uses its animation tag")
    role: StringProperty(name="Role", options={"HIDDEN"}, default="")  # type: ignore
    special_mode: IntProperty(name="Mode", default=0, min=0)  # type: ignore
    target_mode: IntProperty(name="Target Mode", default=-1, min=-1)  # type: ignore
    # Linked timing sliders
    start_to_loop: FloatProperty(name="Start→Loop", default=0.33, min=0.0, max=1.0,update=_on_phase_split_changed)  # type: ignore
    loop_to_end: FloatProperty(name="Loop→End", default=0.66, min=0.0, max=1.0,update=_on_phase_split_changed)  # type: ignore
    cast_to_resolve: FloatProperty(
        name="Cast→Resolve",
        default=0.5,
        min=0.0,
        max=1.0,
        update=_update_cast_to_resolve,
    )  # type: ignore
    variants: CollectionProperty(type=AnimVariantPG)  # type: ignore
    active_variant: IntProperty(default=0)  # type: ignore


def _on_hovering_ground_changed(self, _context):
    if not _ANIMSET_LOADING:
        # Native export maps global attribute 1 to runtime timing attribute 0.
        self.timing_hovering_ground = self.hovering_ground


class AnimSetState(bpy.types.PropertyGroup):
    saved_edit_signature:StringProperty(default='',options={'HIDDEN','SKIP_SAVE'})
    model_key:StringProperty(default='',options={'HIDDEN','SKIP_SAVE'})
    source_signature:StringProperty(default='',options={'HIDDEN','SKIP_SAVE'})
    source_changed:BoolProperty(default=False,options={'HIDDEN','SKIP_SAVE'})
    show_motion_settings:BoolProperty(name='Motion Settings',default=False,options={'SKIP_SAVE'},
        description='Walk/run reference speeds, terrain alignment and flight response settings')
    represented_timings:StringProperty(default='[]',options={'HIDDEN'})
    timing_hovering_ground: BoolProperty(name='Hovering Pushback Response', default=False,
        description='Timing attribute: use the simulation hovering orientation path during pushback. Does not grant flight or change the animation keys')
    show_ik_settings: BoolProperty(name='IK Limits', default=False,
        description='Per-bone engine IK purposes, angle limits and damping; select a pose bone')
    show_ik_advanced: BoolProperty(name='Advanced IK Settings', default=False, options={'SKIP_SAVE'},
        description='Edit preserved chain order, inversion and per-axis damping; these cannot be inferred from animation keys')

    show_scripted_help: BoolProperty(name='Scripted animations',default=False,
        description='A map script can play an exported SKA by filename at an event, once or looping; no extra AnimationSet action is needed')
    # Basics
    default_run_speed: FloatProperty(name="Run Reference Speed", default=BASIC_DEFAULTS['default_run_speed'],
        min=-FLOAT32_MAX, max=FLOAT32_MAX, soft_min=0.0, soft_max=10.0,
        description="Speed the run clip was authored for. The engine scales playback with movement and model scale, and uses the walk/run midpoint to choose the clip. Does not set gameplay speed. Use a positive value; zero prevents starting the movement clip")  # type: ignore
    default_walk_speed: FloatProperty(name="Walk Reference Speed", default=BASIC_DEFAULTS['default_walk_speed'],
        min=-FLOAT32_MAX, max=FLOAT32_MAX, soft_min=0.0, soft_max=10.0,
        description="Speed the walk clip was authored for. The engine scales playback with movement and model scale, and uses the walk/run midpoint to choose the clip. Does not set gameplay speed. Use a positive value; zero prevents starting the movement clip")  # type: ignore
    fly_bank_scale: FloatProperty(name="Turn Banking", default=BASIC_DEFAULTS['fly_bank_scale'],
        min=-FLOAT32_MAX, max=FLOAT32_MAX, soft_min=0.0, soft_max=5.0,
        description="Scales the flying unit's lean during turns. Zero removes this banking contribution; negative values reverse it. The resulting bank angle is limited by the engine, not this setting. Runtime effect; not a Blender clip modifier")  # type: ignore
    fly_accel_scale: FloatProperty(name="Movement Pitch", default=BASIC_DEFAULTS['fly_accel_scale'],
        min=-FLOAT32_MAX, max=FLOAT32_MAX, soft_min=0.0, soft_max=5.0,
        description="Scales the flying unit's speed-dependent pitch. The engine also changes the response with acceleration. Zero removes this contribution. Runtime effect; not a Blender clip modifier")  # type: ignore
    fly_hit_scale: FloatProperty(name="Hit Displacement", default=BASIC_DEFAULTS['fly_hit_scale'],
        min=-FLOAT32_MAX, max=FLOAT32_MAX, soft_min=0.0, soft_max=5.0,
        description="Scales the spatial hit-response offset of flying units. Zero removes this offset, not the hit animation; negative values reverse its direction. Runtime effect; not a Blender clip modifier")  # type: ignore

    mode_change_type: BoolProperty(name="Partial Mode Change", default=False,
        description="Play the mode-change clip as an additional animation while the main animation continues. Disabled: use the mode-change clip as the main animation. Needs the game's mode setup and a Mode Change mapping")  # type: ignore
    hovering_ground: BoolProperty(name="Hovering Ground Unit", default=False, update=_on_hovering_ground_changed,
        description="Enables the unit's hovering/flying motion path, including flight lean and hit offsets, and changes the flying death trajectory handling. Does not set a flight height or make a unit fly in gameplay")  # type: ignore
    align_to_terrain: BoolProperty(name="Align to Terrain", default=False,
        description="Tilt a ground unit to follow the terrain slope. This alignment path is skipped for flying units. Does not change collision, navigation or the mesh in Blender")  # type: ignore
    show_flight_settings: BoolProperty(name="Flight", default=False,
        description="Runtime motion settings for flying and hovering units")  # type: ignore

    # Mode (Dynamic))
    show_mode: EnumProperty(name="Mode", items=_mode_items, default=0)  # type: ignore

    # AnimModeKeys
    mode_keys: CollectionProperty(type=ModeKeyPG)  # type: ignore
    active_mode_key: IntProperty(default=0)  # type: ignore


# ---------------------------------------------------------------------------
# Active model helpers (DRSModel_* collection + armature presence)
# ---------------------------------------------------------------------------


def _active_model() -> Optional[bpy.types.Collection]:
    return _active_top_drsmodel()


def _find_armature(col: bpy.types.Collection) -> Optional[bpy.types.Object]:
    rigs = [obj for obj in col.all_objects if obj.type == 'ARMATURE' and not obj.get('_sr_bmg_pose_instance')] if col else []
    return next((obj for obj in rigs if 'Control_Rig' not in obj.name), next(iter(rigs), None))


# ---------------------------------------------------------------------------
# Read/Write between blob and UI state
# ---------------------------------------------------------------------------


def _state() -> AnimSetState:
    return bpy.context.window_manager.drs_anim_state


@_without_property_updates
@_transactional_editor_read
def _refresh_state_from_blob(col: bpy.types.Collection):
    st = _state()
    if st.model_key and st.model_key!=_model_key(col):
        if any(_model_key(item)==st.model_key for item in bpy.data.collections):
            _MODEL_DRAFTS[st.model_key]=_snapshot_editor(st)
    b = _read_blob(col)
    st.timing_hovering_ground = timing_hovering(b.get('timing_attribute_words', []))
    st.default_run_speed = float(b.get("default_run_speed", BASIC_DEFAULTS['default_run_speed']))
    st.default_walk_speed = float(b.get("default_walk_speed", BASIC_DEFAULTS['default_walk_speed']))
    st.mode_change_type = int(b.get("mode_change_type", 0)) == 1
    st.fly_bank_scale = float(b.get("fly_bank_scale", BASIC_DEFAULTS['fly_bank_scale']))
    st.fly_accel_scale = float(b.get("fly_accel_scale", BASIC_DEFAULTS['fly_accel_scale']))
    st.fly_hit_scale = float(b.get("fly_hit_scale", BASIC_DEFAULTS['fly_hit_scale']))
    st.hovering_ground = int(b.get("hovering_ground", 0)) == 1
    st.align_to_terrain = int(b.get("align_to_terrain", 0)) == 1

    st.mode_keys.clear()
    # First pass: build entries
    tmp = []
    for mkd in b.get("mode_keys", []):
        mk: ModeKeyPG = st.mode_keys.add()
        mk.vis_job = str(int(mkd.get("vis_job", 0)))
        mk.ability_name = ""
        mk.artist_label = str(mkd.get('artist_label', ''))
        mk.role = VIS_JOB_TO_ROLE.get(int(mk.vis_job), mkd.get("role", ""))
        mk.special_mode = int(mkd.get("special_mode", 0))
        mk.start_to_loop = float(mkd.get("start_to_loop", 0.33))
        mk.loop_to_end = float(mkd.get("loop_to_end", 0.66))
        mk.cast_to_resolve = float(mkd.get("cast_to_resolve", 0.5))
        mk.variants.clear()
        vlist = []
        for vd in mkd.get("variants", []):
            v = mk.variants.add()
            v.weight = int(vd.get("weight", 100))
            v.start = float(vd.get("start", 0.0))
            v.end = float(vd.get("end", 1.0))
            v.allows_ik = bool(int(vd.get("allows_ik", 1)))
            v.force_no_blend = bool(int(vd.get("force_no_blend", 0)))

            raw_file = (vd.get("file") or "").strip()
            v.raw_ska = _norm_ska_name(raw_file)
            v.file = _resolve_action_name(raw_file)  # UI value
            v.markers_empty=bool(vd.get('markers_empty',False))

            vlist.append(v)
        tmp.append((mk, vlist))

    # --- Map markers from blob to variants (by (anim_id=vis_job, file)) ---
    marker_map = {}  # (vis_job:int, ska:str) -> marker dict (includes marker id)
    for ms in b.get("marker_sets", []) or []:
        try:
            vj = int(ms.get("anim_id", 0) or 0)
            ska = _norm_ska_name(ms.get("file", "") or "")
            m = (ms.get("markers") or [{}])[0] or {}

            # accept both position/direction and pos/dir
            pos = m.get("position")
            if pos is None:
                pos = m.get("pos", [0.0, 0.0, 0.0])
            dire = m.get("direction")
            if dire is None:
                dire = m.get("dir", [0.0, 0.0, 1.0])

            # keep marker id as string in UI
            am_id = ms.get("animation_marker_id", "")  # may be int in older blobs
            am_id_str = str(am_id) if am_id is not None else ""

            marker_map[(vj, ska)] = {
                "source": ms,
                "is_spawn_animation": int(m.get("is_spawn_animation", 0) or 0),
                "time": float(m.get("time", 0.0) or 0.0),
                "position": list(pos),
                "direction": list(dire),
                "animation_marker_id": am_id_str,
            }
        except Exception:
            continue

    # --- Build timings pool (dedup) ---
    # key: (animation_type:int, animation_tag_id:int, is_enter_mode:int)
    # val: list of unique timing dicts (each can be consumed once)
    def _animtype_to_int(name_or_num) -> int:
        s = f"{name_or_num}".strip()
        if s in DRS_ANIM_TYPE:
            return int(DRS_ANIM_TYPE[s])
        try:
            return int(s)
        except Exception:
            return 0

    timings_pool: dict[tuple[int, int, int], list[dict]] = {}
    seen_sigs: dict[tuple[int, int, int], set] = {}

    for grp in b.get("timings", []) or []:
        # accept name or int for animation_type; input blobs vary
        atype_int = _animtype_to_int(grp.get("animation_type", 0))
        tag = int(grp.get("animation_tag_id", grp.get("tag_id", 0)) or 0)
        enter = int(
            grp.get("is_enter_mode", grp.get("is_enter_mode_animation", 0)) or 0
        )
        key = (atype_int, tag, enter)
        lst = timings_pool.setdefault(key, [])
        ded = seen_sigs.setdefault(key, set())

        for v in grp.get("variants", []) or []:
            tv = {
                "source": v,
                "variant_index": int(v.get("variant_index", 0)),
                "weight": int(v.get("weight", 100) or 100),
                "cast_ms": int(v.get("cast_ms", 0) or 0),
                "resolve_ms": int(
                    v.get("resolve_ms", v.get("cast_resolve_ms", 0)) or 0
                ),
                "direction": list(v.get("direction") or [0.0, 0.0, 1.0]),
                # keep marker id as string in UI
                "animation_marker_id": str(v.get("animation_marker_id", 0) or "0"),
            }
            # signature for dedup (values only; ignore variant_index which caused the collision)
            sig = (
                tv["variant_index"],
                tv["cast_ms"],
                tv["resolve_ms"],
                tuple(float(x) for x in tv["direction"]),
                int(tv["animation_marker_id"] or "0"),
            )
            if sig in ded:
                continue
            ded.add(sig)
            lst.append(tv)

    def _v_of(item):
        return item[0] if isinstance(item, tuple) else item

    # attach markers to variants (use the raw SKA captured above!)
    for mk, vlist in tmp:
        vj = int(mk.vis_job)
        requires = _visjob_requires_marker(vj)
        for item in vlist:
            v = _v_of(item)
            ska = (
                item[1]
                if isinstance(item, tuple)
                else (
                    getattr(v, "raw_ska", "")
                    or _norm_ska_name(v.file if v.file and v.file != "NONE" else "")
                )
            )
            if not ska:
                continue
            found = marker_map.get((vj, ska))
            if found:
                v.source_marker = json.dumps(found["source"])
                v.marker_has = bool(found['source'].get('markers'))
                v.markers_empty=not v.marker_has
                v.marker_is_spawn = bool(int(found.get("is_spawn_animation", 0)))
                v.marker_time = float(found.get("time", 0.0))
                v.marker_pos = list(found.get("position", [0.0, 0.0, 0.0]))
                v.marker_dir = list(found.get("direction", [0.0, 0.0, 1.0]))
                v.timing_marker_id = str(found.get("animation_marker_id", "") or "")
            elif requires and not v.markers_empty:
                d = _marker_defaults_for_visjob(vj)
                v.marker_has = True
                v.marker_is_spawn = bool(int(d["is_spawn_animation"]))
                v.marker_time = float(d["time"])
                v.marker_pos = list(d["position"])
                v.marker_dir = list(d["direction"])
                v.timing_marker_id = v.timing_marker_id or str(animation_file_crc(v.raw_ska or _norm_ska_name(v.file)))

    # helper to get action length in ms (rounded int)
    def _act_ms(act_name: str) -> int:
        if not act_name or act_name == "NONE":
            return 0
        act = bpy.data.actions.get(act_name)
        if not act:
            return 0
        frames = _action_span_frames(act)
        fps = _action_effective_fps(act)
        return int(round((frames / fps) * 1000.0))

    # consume candidates from the pool (so they aren't reused elsewhere)
    def _pick_by_marker(cands: list[dict], marker_id_str: str) -> dict | None:
        if not marker_id_str:
            return None
        for i, t in enumerate(cands):
            if str(t.get("animation_marker_id", "") or "") == marker_id_str:
                return cands.pop(i)
        return None

    def _pick_by_duration(cands: list[dict], target_ms: int) -> dict | None:
        if not cands:
            return None
        best_i, best_d = -1, 1e18
        for i, t in enumerate(cands):
            d = abs(int(t.get("resolve_ms", 0) or 0) - int(target_ms))
            if d < best_d:
                best_d, best_i = d, i
        # small safety: exact or very close match preferred
        if best_i >= 0:
            return cands.pop(best_i)
        return None

    # attach timings per ModeKey using marker id when needed, otherwise by duration
    for mk, vlist in tmp:
        # timing spec for this vis job + role
        try:
            vj = int(mk.vis_job)
        except Exception:
            vj = 0
        spec = _visjob_timing_spec(vj, mk.role or "")
        if not spec:
            # No timing spec for this vis_job/role → skip attaching timings for this ModeKey
            # (prevents AttributeError on reload)
            continue

        atype_int = _animtype_to_int(spec.get("animation_type", 0))
        tag = int(spec.get("tag_id", spec.get("animation_tag_id", 0)) or 0)
        enter = int(mk.special_mode)
        key = (atype_int, tag, enter)

        # nothing to attach
        cands = timings_pool.get(key, [])
        requires_marker = _visjob_requires_marker(vj)

        for idx, v in enumerate(vlist):
            # A catalog entry does not prove the imported file has a timing.
            v.timing_has = False
            # keep the spec readable in UI (string OK), we export ints later
            try:
                inv = {v: k for k, v in DRS_ANIM_TYPE.items()}
                v.timing_type = inv.get(atype_int, str(atype_int))
            except Exception:
                v.timing_type = str(atype_int)
            v.timing_tag_id = tag
            v.timing_is_enter = enter
            v.timing_variant_index = idx

            # try to pick a matching timing
            picked = None
            ska = getattr(v, "raw_ska", "") or _norm_ska_name(
                v.file if v.file and v.file != "NONE" else ""
            )
            # 1) by marker id when required
            if requires_marker:
                mid = ""
                mm = marker_map.get((vj, ska))
                if mm:
                    mid = str(mm.get("animation_marker_id", "") or "")
                # if UI already has a marker id, prefer that
                mid = str(getattr(v, "timing_marker_id", "") or mid)
                picked = _pick_by_marker(cands, mid)

            # 2) otherwise by duration (resolve part is the full action length here)
            if picked is None:
                total_ms = _act_ms(v.file)
                picked = _pick_by_duration(cands, total_ms)

            if picked is None:
                # default (derive from the action + marker, nothing fancy)
                total_ms = _act_ms(v.file)
                v.resolve_ms = int(total_ms)
                v.timing_cast_ms = int(round(float(mk.cast_to_resolve) * total_ms))
                v.timing_dir = list(getattr(v, "marker_dir", (0.0, 0.0, 1.0)))
                if requires_marker:
                    mm = marker_map.get((vj, ska))
                    v.timing_marker_id = str(
                        (mm.get("animation_marker_id") if mm else "")
                        or getattr(v, "timing_marker_id", "")
                        or str(animation_file_crc(v.raw_ska or _norm_ska_name(v.file)))
                    )
                else:
                    v.timing_marker_id = getattr(v, "timing_marker_id", "") or "0"
            else:
                v.timing_has = True
                v.source_timing = json.dumps(picked["source"])
                v.timing_variant_index = picked["variant_index"]
                v.timing_cast_ms = int(picked.get("cast_ms", 0) or 0)
                v.resolve_ms = int(picked.get("resolve_ms", 0) or 0)
                v.timing_dir = list(picked.get("direction") or [0.0, 0.0, 1.0])
                v.timing_marker_id = str(
                    picked.get("animation_marker_id", "")
                    or (getattr(v, "timing_marker_id", "") or "")
                )

    # Second pass: derive sliders from actual variants (file truth)
    # - Cast: for EVERY cast-* ModeKey, set cast_to_resolve = its first variant's end
    # - S/L/E: keep grouped timing (Start.end, Loop.end) per ability+special
    def _rolekey(mk):
        r = (mk.role or "").lower()
        if r.endswith("start"):
            return "start"
        if r.endswith("loop"):
            return "loop"
        if r.endswith("end"):
            return "end"
        if "cast" in r and "resolve" not in r:
            return "cast"
        return r

    # 2a) CAST
    for mk, vlist in tmp:
        r = (mk.role or "").lower()
        if "cast" in r and "resolve" not in r:
            if vlist:
                mk.cast_to_resolve = float(_v_of(vlist[0]).end)

    # 2b) S/L/E grouped per (ability, special)
    buckets = {}
    for mk, vlist in tmp:
        ab = _infer_ability_for_visjob(int(mk.vis_job), st)
        buckets.setdefault((ab, mk.special_mode), []).append((mk, vlist))

    for (_ab, _sp), items in buckets.items():
        roles = {}
        for mk, vlist in items:
            roles[_rolekey(mk)] = (mk, vlist)
        if "start" in roles and "loop" in roles:
            mk_s, vl_s = roles["start"]
            _mk_l, vl_l = roles["loop"]
            if vl_s:
                mk_s.start_to_loop = float(_v_of(vl_s[0]).end)
            if vl_l:
                mk_s.loop_to_end = float(_v_of(vl_l[0]).end)

    st.represented_timings=json.dumps([
        [_animtype_to_int(v.timing_type),v.timing_tag_id,v.timing_is_enter,
         int(json.loads(v.source_timing).get('variant_index',vi))]
        for mk in st.mode_keys for vi,v in enumerate(mk.variants) if v.source_timing])

    # Native records store independent files/ranges, not a shared-clip flag.
    # Infer the authoring layout only when its ranges actually form a sequence.
    seen=set()
    for index,mk in enumerate(st.mode_keys):
        group=_phase_group(st,index)
        ids=tuple(i for i,_ in group)
        if ids in seen:continue
        seen.add(ids)
        saved=next((b['mode_keys'][i].get('phase_layout') for i,_ in group
                    if b['mode_keys'][i].get('phase_layout')),None)
        shared=len(group)>1
        for vi in range(max((len(m.variants) for _,m in group),default=0)):
            entries=[m.variants[vi] for _,m in group if vi<len(m.variants)]
            shared=shared and len(entries)==len(group) and len({_variant_filename(v) for v in entries})==1
            shared=shared and all(abs(a.end-z.start)<1e-5 for a,z in zip(entries,entries[1:]))
        for i,phase in group:
            phase.phase_layout=saved or ('SHARED' if shared else 'SEPARATE')
            for vi,entry in enumerate(phase.variants):
                vd=b['mode_keys'][i]['variants'][vi]
                entry.manual_timings=bool(vd.get('manual_timings',False))
                entry.source_phase=_phase_signature(st,i,vi)

    try:
        modes = sorted(_available_modes())
        st = _state()
        if not modes:
            st.show_mode = "0"
        else:
            cur = getattr(st, "show_mode", "")
            if cur == "" or (cur not in {str(m) for m in modes}):
                st.show_mode = str(modes[0])
    except Exception:
        pass

    # Print all actions used by the model's armature for debugging
    arm = _find_armature(col)
    used_actions = set()
    if arm:
        for mk, vlist in tmp:
            for item in vlist:
                v = _v_of(item)
                if v.file and v.file != "NONE":
                    used_actions.add(v.file)

    # Build/update hidden marker objects for all present markers
    _sync_marker_objects_from_state(used_actions)
    _editor_loaded(col)


def _write_state_to_blob(col: bpy.types.Collection):
    st = _state()
    # Saving must not depend on whether Blender has drawn a phase's panel.
    for mi,mk in enumerate(st.mode_keys):
        for vi,variant in enumerate(mk.variants):
            if not variant.timing_has and _variant_filename(variant):
                _recompute_timing_for_variant(st,mi,vi)
    b = {
        "default_run_speed": float(st.default_run_speed),
        "default_walk_speed": float(st.default_walk_speed),
        "mode_change_type": int(st.mode_change_type),
        "hovering_ground": int(st.hovering_ground),
        "fly_bank_scale": float(st.fly_bank_scale),
        "fly_accel_scale": float(st.fly_accel_scale),
        "fly_hit_scale": float(st.fly_hit_scale),
        "align_to_terrain": int(st.align_to_terrain),
        "mode_keys": [],
        "marker_sets": [],
        "timings": [],
    }
    source_blob = _read_blob(col)
    b["ik_transform_words"] = deepcopy(source_blob.get("ik_transform_words", []))
    b['timing_attribute_words'] = with_timing_hovering(
        source_blob.get('timing_attribute_words', []), st.timing_hovering_ground)
    # collect for marker_sets while writing mode_keys
    emitted_ms = set()  # guard against duplicates
    # --- Build timings groups in-memory first ---
    groups: dict[tuple[int, int, int], dict[int, dict]] = {}

    for mk in st.mode_keys:
        try:
            vj = int(mk.vis_job)
        except Exception:  # noqa: BLE001
            vj = 0

        md = {
            "vis_job": vj,
            "role": mk.role,
            "special_mode": int(mk.special_mode),
            "start_to_loop": float(mk.start_to_loop),
            "loop_to_end": float(mk.loop_to_end),
            "cast_to_resolve": float(mk.cast_to_resolve),
            "phase_layout":mk.phase_layout,
            "variants": [],
        }
        if mk.artist_label:md['artist_label'] = mk.artist_label

        requires = _visjob_requires_marker(vj)

        for v in mk.variants:
            file_name = v.raw_ska if v.file == "NONE" else v.file
            md["variants"].append(
                {
                    "weight": int(v.weight),
                    "start": float(v.start),
                    "end": float(v.end),
                    "allows_ik": 1 if v.allows_ik else 0,
                    "force_no_blend": 1 if v.force_no_blend else 0,
                    "file": file_name,
                    "manual_timings":bool(v.manual_timings),
                    "markers_empty":bool(v.markers_empty),
                }
            )

            # Emit marker set only if required AND present (marker_has)
            ska = _norm_ska_name(file_name)
            if ska and (v.marker_has or v.markers_empty):
                key = (vj, ska)
                if key in emitted_ms:
                    continue
                emitted_ms.add(key)
                source = json.loads(v.source_marker) if v.source_marker else {}
                same_file = source.get("file") == ska
                crc = preserve_animation_crc(source.get("animation_marker_id"), ska) if same_file else animation_file_crc(ska)
                v.timing_marker_id = str(crc)
                b["marker_sets"].append(
                    {
                        "anim_id": int(vj),
                        "file": ska,  # UI uses 'file' name
                        "animation_marker_id": str(crc),
                        "markers": _current_markers(v),
                    }
                )

        b["mode_keys"].append(md)

    def _animtype_to_int(name_or_num: str) -> int:
        s = (name_or_num or "").strip()
        if s in DRS_ANIM_TYPE:
            return int(DRS_ANIM_TYPE[s])
        try:
            return int(s)  # already numeric string
        except Exception:
            return 0

    def _resolve_ms_for_export(v) -> int:
        dur = int(getattr(v, "resolve_ms", 0) or 0)
        if dur > 0:
            return dur

        act_name = (getattr(v, "file", "") or "").strip()
        if not act_name or act_name == "NONE":
            return 0

        act = bpy.data.actions.get(act_name)
        if not act:
            return 0

        fps = _action_effective_fps(act)
        return int(round((_action_span_frames(act) / fps) * 1000.0))

    def _cast_ms_for_export(mk, v) -> int:
        dur = _resolve_ms_for_export(v)
        # cast_ms is a direct time proportion of total duration
        if getattr(v, "marker_has", False):
            frac = float(getattr(v, "marker_time", 0.0) or 0.0)
        else:
            frac = float(getattr(mk, "cast_to_resolve", 0.0) or 0.0)
        frac = max(0.0, min(1.0, frac))
        return int(round(dur * frac))

    for mk_index,mk in enumerate(st.mode_keys):
        for idx, v in enumerate(mk.variants):
            if not _variant_filename(v):continue
            if getattr(v, "timing_has", False):
                ty_int = _animtype_to_int(getattr(v, "timing_type", ""))
                tag = int(getattr(v, "timing_tag_id", 0) or 0)
                enter = int(getattr(v, "timing_is_enter", 0) or 0)
                tkey = (ty_int, tag, enter)
                if tkey not in groups:
                    groups[tkey] = {}
                source_timing = json.loads(v.source_timing) if v.source_timing else {}
                source_index = int(source_timing.get("variant_index", idx))
                if source_index not in groups[tkey]:
                    resolve_ms = _resolve_ms_for_export(v)
                    groups[tkey][source_index] = {
                        "variant_index": source_index,
                        "weight": int(v.weight),
                        "cast_ms": _cast_ms_for_export(mk, v),
                        "resolve_ms": int(resolve_ms),
                        "direction": [
                            float(x) for x in (v.marker_dir if v.marker_has else v.timing_dir)
                        ],
                        "animation_marker_id": preserve_animation_crc(
                            getattr(v, "timing_marker_id", ""),
                            _norm_ska_name(v.raw_ska or v.file),
                        ),
                    }
                    result = groups[tkey][source_index]
                    # Keep the stored offset if the UI did not edit its timing.
                    if source_timing and v.timing_cast_ms == source_timing.get("cast_ms") and v.resolve_ms == source_timing.get("resolve_ms"):
                        result["cast_ms"] = int(v.timing_cast_ms)
                    if "timings" in source_timing:
                        events = deepcopy(source_timing["timings"])
                        if events:
                            events[0].update({k: result[k] for k in ("cast_ms", "resolve_ms", "direction", "animation_marker_id")})
                        result["timings"] = events
                    marker_set=next((ms for ms in b['marker_sets'] if ms['anim_id']==int(mk.vis_job)
                                     and ms['file']==_norm_ska_name(v.raw_ska or v.file)),{})
                    authored=_authored_timing_events(st,mk_index,idx,marker_set.get('markers',[]))
                    if authored is not None:
                        result['timings']=authored
                        if authored:result.update(authored[0])

    # Preserve marker groups for jobs not shown in the compact editor.
    visible = {(int(m.vis_job), _norm_ska_name(v.raw_ska or v.file)) for m in st.mode_keys for v in m.variants}
    for marker_group in source_blob.get("marker_sets", []):
        key = (int(marker_group.get("anim_id", 0)), _norm_ska_name(marker_group.get("file", "")))
        if key not in visible and key not in emitted_ms:
            # Retain groups only for still-present jobs, not deleted mappings.
            if any(int(m.vis_job) == key[0] for m in st.mode_keys):
                b["marker_sets"].append(deepcopy(marker_group))

    # materialize into blob (overwrite any previous timings fully)
    b["timings"] = []
    for (ty_int, tag, enter), lut in groups.items():
        b["timings"].append(
            {
                "animation_type": int(ty_int),  # numeric for DRS writer
                "animation_tag_id": int(tag),
                "is_enter_mode": int(enter),
                "variants": [lut[k] for k in sorted(lut.keys())],
            }
        )

    # Keep source-only categories and variants. A represented variant that the
    # artist removed is deliberately omitted rather than restored here.
    represented={tuple(key) for key in json.loads(st.represented_timings)}
    for source in source_blob.get('timings',[]):
        key=(_animtype_to_int(str(source['animation_type'])),int(source.get('animation_tag_id',source.get('tag_id',0))),
             int(source.get('is_enter_mode',source.get('is_enter_mode_animation',0))))
        destination=next((g for g in b['timings'] if (g['animation_type'],g['animation_tag_id'],g['is_enter_mode'])==key),None)
        written={int(v['variant_index']) for v in destination['variants']} if destination else set()
        retained=[deepcopy(v) for v in source.get('variants',[])
                  if (*key,int(v.get('variant_index',0))) not in represented
                  and int(v.get('variant_index',0)) not in written]
        if retained or (not source.get('variants') and destination is None):
            if destination:destination['variants'].extend(retained)
            else:
                destination=deepcopy(source);destination['variants']=retained
                destination.update(animation_type=key[0],animation_tag_id=key[1],is_enter_mode=key[2])
                b['timings'].append(destination)

    _write_blob(col, b)
    _editor_loaded(col)


# ---------------------------------------------------------------------------
# Operators: Add/Remove, Init/Reinit/Clear, Playback
# ---------------------------------------------------------------------------


def _initialize_profile(col, profile, replace_existing=False):
    """Populate normal Add Ability entries so markers/timings get the same defaults."""
    st = _state()
    if st.model_key!=_model_key(col):_poll_editor_refresh()
    if replace_existing:
        st.mode_keys.clear()
        st.active_mode_key = 0
    col['_sr_animation_profile'] = profile
    for ability in starter_abilities(profile, _find_armature(col) is not None):
        bpy.ops.drs.modekey_add_ability(ability=ability, mode=0)
    st.show_mode = '0'
    _editor_loaded(col,saved=False)
    _redraw_ui()


class DRS_OT_AnimSet_InitUnit(bpy.types.Operator):
    """Compatibility entry point for scripts creating a unit starter layout."""

    bl_idname = "drs.animset_init_unit"
    bl_label = "Init Unit Animations"
    bl_options = {"INTERNAL", "UNDO"}

    def execute(self, _ctx):
        col = _active_model()
        if col is None:
            self.report({'ERROR'}, 'Select a model first')
            return {'CANCELLED'}
        _initialize_profile(col, 'UNIT')
        return {'FINISHED'}


class DRS_OT_AnimSet_ClearAll(bpy.types.Operator):
    """Remove all animation set data from the active model."""

    bl_idname = "drs.animset_clear_all"
    bl_label = "Remove All"
    bl_options = {"INTERNAL"}

    def execute(self, _ctx):
        _invalidate_actions_enum()
        st = _state()
        st.mode_keys.clear()
        st.active_mode_key = 0
        return {"FINISHED"}


class DRS_OT_AnimSet_Reinit(bpy.types.Operator):
    """Choose a model type and add its animation starter layout."""

    bl_idname = "drs.animset_reinit"
    bl_label = "Initialize Animation Set"
    bl_options = {"INTERNAL", "UNDO"}

    profile: EnumProperty(name='Model Type', items=PROFILE_ITEMS, default='STATIC')  # type: ignore
    replace_existing: BoolProperty(name='Replace Existing Mappings', default=False,
        description='Remove existing mappings before adding the starter layout. Actions are kept')  # type: ignore
    target_collection: StringProperty(options={'HIDDEN'})  # type: ignore

    @classmethod
    def poll(cls, context):
        return _active_top_drsmodel(context) is not None

    def invoke(self, context, _event):
        col = _active_top_drsmodel(context)
        self.target_collection = col.name
        fallback = 'BUILDING' if 'sr_impex_meshgrid_blob' in col else (
            'UNIT' if _find_armature(col) is not None else 'STATIC')
        self.profile = _model_profile(col) or fallback
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, _context):
        self.layout.prop(self, 'profile')
        col = bpy.data.collections.get(self.target_collection) if self.target_collection else _active_model()
        abilities = starter_abilities(self.profile, col is not None and _find_armature(col) is not None)
        self.layout.label(text=', '.join(abilities) if abilities else 'No skeletal animation mappings needed.')
        self.layout.prop(self, 'replace_existing')
        if abilities:
            self.layout.label(text='Assign an Action to each new entry, then Save.', icon='INFO')

    def execute(self, _ctx):
        col = _active_model()
        if col is None or (self.target_collection and col.name != self.target_collection):
            self.report({'ERROR'}, 'Select the model this dialog was opened for')
            return {'CANCELLED'}
        if self.profile in {'UNIT', 'ANIMATED_OBJECT'} and _find_armature(col) is None:
            self.report({'ERROR'}, 'This model type needs an armature. Add or import its skeleton first')
            return {'CANCELLED'}
        _invalidate_actions_enum()
        _initialize_profile(col, self.profile, self.replace_existing)
        if starter_abilities(self.profile, _find_armature(col) is not None):
            self.report({'INFO'}, 'Starter layout ready. Assign Actions and Save the AnimationSet')
        else:
            self.report({'INFO'}, 'No skeletal mappings needed. Save to keep this AnimationSet')
        return {'FINISHED'}


class DRS_OT_ModeKey_AddAbility(bpy.types.Operator):
    bl_description = 'Add an animation mapping for a gameplay action such as Idle or Walk'
    bl_idname = "drs.modekey_add_ability"
    bl_label = "Add Ability"
    bl_options = {"INTERNAL"}

    ability: StringProperty(default="")  # type: ignore
    mode: IntProperty(default=0)  # type: ignore

    def execute(self, _ctx):
        generic = self.ability in _GENERIC_SLOTS
        candidate = _generic_slot_candidate(self.ability, self.mode) if generic else None
        if generic and candidate is None:
            self.report({'WARNING'}, 'No compatible free ability slot for this model')
            return {'CANCELLED'}
        ability = candidate[0] if generic else self.ability
        reason=_ability_disabled_reason(ability,self.mode)
        if reason:
            self.report({'WARNING'},reason)
            return {'CANCELLED'}
        st = _state()
        ability_data = _iter_all_abilities().get(ability) or {}
        existing = {(int(m.vis_job), int(m.special_mode)) for m in st.mode_keys}
        col = _active_top_drsmodel()

        added = False
        for comp in ability_data.get("components", []):
            vis = int(comp.get("vis_job_id", -1))
            if vis < 0:
                continue
            key = (vis, int(self.mode))
            if key in existing:
                continue  # uniqueness enforced
            mk = st.mode_keys.add()
            mk.vis_job = str(vis)
            mk.ability_name = ability
            mk.role = comp.get("role", "")
            mk.special_mode = int(self.mode)
            # If this component is a ModeSwitch, set connector and ensure target mode exists
            dst = _parse_modeswitch_target(mk.role, int(self.mode))
            if dst is not None:
                mk.target_mode = int(dst)
                # auto-create target mode in UI if it's new
                if col and int(dst) not in _available_modes():
                    _register_extra_mode(col, int(dst))
            else:
                mk.target_mode = -1
            v = mk.variants.add()
            v.weight, v.start, v.end, v.allows_ik, v.file, v.force_no_blend = (
                100,
                0.0,
                1.0,
                True,
                "NONE",
                False,
            )
            # after the existing v.* assignments:
            try:
                vj = int(mk.vis_job)
            except Exception:
                vj = 0
            if _visjob_requires_marker(vj):
                d = _marker_defaults_for_visjob(vj)
                v.marker_has = True
                v.marker_is_spawn = bool(int(d["is_spawn_animation"]))
                v.marker_time = float(d["time"])
                v.marker_pos = d["position"]
                v.marker_dir = d["direction"]

            existing.add(key)
            added = True

        if added:
            for i,mk in enumerate(st.mode_keys):
                if mk.ability_name==ability and mk.special_mode==self.mode:
                    _apply_shared_ranges(st,i)
            if generic:
                labels = {m.artist_label for m in st.mode_keys if m.artist_label}
                number = 1
                while f'Ability {number}' in labels:number += 1
                for mk in st.mode_keys:
                    if mk.ability_name==ability and mk.special_mode==self.mode:
                        mk.artist_label=f'Ability {number}'
                self.report({'INFO'}, f"Use animation tag {candidate[1]} in the game ability")
        _redraw_ui()
        return {"FINISHED" if added else "CANCELLED"}


class DRS_OT_ModeKey_Remove(bpy.types.Operator):
    bl_description = 'Remove the selected animation mapping; keep its Blender Action'
    bl_idname = "drs.modekey_remove"
    bl_label = "Remove"
    bl_options = {"INTERNAL"}
    index: IntProperty(default=-1)  # type: ignore

    def execute(self, _ctx):
        st = _state()
        if 0 <= self.index < len(st.mode_keys):
            st.mode_keys.remove(self.index)
            st.active_mode_key = min(st.active_mode_key, len(st.mode_keys) - 1)
            _redraw_ui()
            return {"FINISHED"}
        return {"CANCELLED"}


# Playback helper (simple, scoped to selected Action)
_playback = {"handler": None, "end": None, "start_subframe": 0.0, "end_subframe": 0.0}


def _clear_playback():
    # Remove old registrations before resetting the stored handler reference.
    while _on_frame in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_frame)
    _playback.update(handler=None, end=None, start_subframe=0.0, end_subframe=0.0)


def _on_frame(scene, _deps):
    endf = _playback.get("end")
    if endf is not None and scene.frame_current >= endf:
        if bpy.context.screen and bpy.context.screen.is_animation_playing:
            subframe = _playback.get("end_subframe", 0.0)
            _clear_playback()
            scene.frame_set(endf, subframe=subframe)
            bpy.ops.screen.animation_play()


def _assign_action(arm: bpy.types.Object, act: bpy.types.Action):
    # robust for Blender 3.x/4.x
    if not arm.animation_data:
        arm.animation_data_create()
    arm.animation_data.action = act


class DRS_OT_PlayRange(bpy.types.Operator):
    bl_description = 'Play the selected animation and its saved clip range on the scene timeline'
    bl_idname = "drs.animset_play_range"
    bl_label = "Play"
    bl_options = {"INTERNAL"}

    mode_key_index: IntProperty(default=-1)  # type: ignore
    start: FloatProperty(default=0.0)  # type: ignore
    end: FloatProperty(default=1.0)  # type: ignore
    playback_mode: EnumProperty(items=[('AUTO', 'Clip', 'Use SKA Loop/Clamp setting'),
        ('LOOP', 'Loop', 'Repeat the selected preview segment'),
        ('ONCE', 'Once', 'Play the selected segment once')], default='AUTO', options={'HIDDEN'})

    def execute(self, context):
        st = _state()
        if not 0 <= self.mode_key_index < len(st.mode_keys):
            print("CANCELLED: invalid mode key index")
            return {"CANCELLED"}
        mk = st.mode_keys[self.mode_key_index]
        if not 0 <= mk.active_variant < len(mk.variants):
            print("CANCELLED: invalid active variant index")
            return {"CANCELLED"}
        v = mk.variants[mk.active_variant]
        act_name = (v.file or "").strip()
        if act_name == "" or act_name == "NONE":
            # try to get the first valid variant instead
            pass
        act = (
            bpy.data.actions.get(act_name) if act_name and act_name != "NONE" else None
        )

        model = _active_model()
        arm = _find_armature(model) if model else None
        if not (act and arm):
            print("CANCELLED: missing action or armature")
            return {"CANCELLED"}

        # Hide all marker objects when a generic play is triggered
        if model:
            _hide_all_markers(model)

        _assign_action(arm, act)
        try:
            original_frame_length = act["frame_length"]
        except Exception:
            original_frame_length = None
            print(f"Warning: Action {act_name} missing 'frame_length' property. Using frame range instead.")

        if original_frame_length is None:
            # Maybe we have a Animation created from scratch and not imported, then it doesent have this value, so we create it from the Action
            original_frame_length = act.frame_range[1] - act.frame_range[0]

        try:
            original_fps = act["original_fps"]
        except Exception:
            original_fps = None
            print(f"Warning: Action {act_name} missing 'original_fps' property. Using current scene fps.")

        if original_fps:
            # Set the scene fps to the original fps of the animation
            _set_scene_effective_fps(context.scene, float(original_fps))

        _clear_playback()

        # Stop any Existing Playback
        if bpy.context.screen and bpy.context.screen.is_animation_playing:
            bpy.ops.screen.animation_play()

        span = float(_action_span_frames(act))
        f0 = float(act.get("ska_start_frame", act.frame_range[0]))

        start_clamped = max(0.0, min(float(self.start), 1.0))
        end_clamped = max(0.0, min(float(self.end), 1.0))
        if end_clamped <= start_clamped:
            end_clamped = min(1.0, start_clamped + (1.0 / max(1.0, span)))

        start_range_float = start_clamped * original_frame_length
        end_range_float = end_clamped * original_frame_length

        start_sub_frame = start_range_float - int(start_range_float)
        end_sub_frame = end_range_float - int(end_range_float)

        start_frame = int(round(f0 + start_clamped * span))
        end_frame = int(round(f0 + end_clamped * span))

        # Enable Show Subframes
        context.scene.show_subframe = True
        context.scene.frame_current = start_frame
        context.scene.frame_start = start_frame
        context.scene.frame_end = end_frame
        if context.scene.use_preview_range:
            context.scene.frame_preview_start = start_frame
            context.scene.frame_preview_end = end_frame
        context.scene.frame_subframe = start_sub_frame

        should_loop = self.playback_mode == 'LOOP' or (
            self.playback_mode == 'AUTO' and int(act.get('repeat', 0)) == 1)
        from sr_impex.blender.animation_utils import configure_clip_playback
        configure_clip_playback(context.scene,act,loop=should_loop,start=start_clamped,end=end_clamped)
        # Blender already loops its scene range; only one-shot previews need a stop handler.
        if not should_loop:
            _playback["handler"] = _on_frame
            _playback["end"] = end_frame
            _playback["start_subframe"] = start_sub_frame
            _playback["end_subframe"] = end_sub_frame
            bpy.app.handlers.frame_change_post.append(_on_frame)

        try:
            bpy.ops.screen.animation_play()
        except Exception as e:  # pylint: disable=bare-except
            print(f"Failed to start playback: {e}")
        return {"FINISHED"}


class DRS_OT_SaveMarkerPlacement(bpy.types.Operator):
    bl_idname = 'drs.animset_save_marker_placement'
    bl_label = 'Save Placement'
    bl_description = 'Read the displayed marker position and arrow direction into the AnimationSet'
    bl_options = {'UNDO', 'INTERNAL'}
    mode_key_index: IntProperty(default=-1)

    def execute(self, context):
        state = _state()
        if not 0 <= self.mode_key_index < len(state.mode_keys):
            return {'CANCELLED'}
        mk = state.mode_keys[self.mode_key_index]
        if not 0 <= mk.active_variant < len(mk.variants):
            return {'CANCELLED'}
        variant = mk.variants[mk.active_variant]
        model = _active_model()
        ska = variant.raw_ska or _norm_ska_name(variant.file)
        key = f'{int(mk.vis_job)}|{ska}'
        obj = next((o for o in model.all_objects if o.get('drs_marker_key')==key), None) if model else None
        if obj is None:
            self.report({'WARNING'}, 'Display the marker first')
            return {'CANCELLED'}
        if obj.get('_sr_marker_index',0)!=variant.selected_marker:
            self.report({'WARNING'},'Display the selected marker before saving its placement')
            return {'CANCELLED'}
        from sr_impex.blender.model_size import helper
        basis = helper(model) or find_game_orientation(model)
        local = basis.matrix_world.inverted_safe() @ obj.matrix_world if basis else obj.matrix_world
        direction = local.to_3x3() @ Vector((0, 0, 1))
        magnitude = float(obj.get('_sr_marker_direction_length', 1.))
        markers=_current_markers(variant)
        if not markers:return {'CANCELLED'}
        index=min(variant.selected_marker,len(markers)-1)
        markers[index]['position']=list(local.translation)
        markers[index]['direction']=list(direction.normalized()*magnitude if direction.length else (0.,0.,0.))
        from .animation_events_editor import apply_markers
        apply_markers(variant,markers)
        return {'FINISHED'}


class DRS_OT_ShowMarker(bpy.types.Operator):
    bl_description = 'Show the timing marker for the selected animation variant'
    bl_idname = "drs.animset_show_marker"
    bl_label = "Display Marker"
    bl_options = {"INTERNAL"}

    mode_key_index: IntProperty(default=-1)  # type: ignore

    def execute(self, context):
        st = _state()
        if not 0 <= self.mode_key_index < len(st.mode_keys):
            return {"CANCELLED"}
        mk = st.mode_keys[self.mode_key_index]
        if not 0 <= mk.active_variant < len(mk.variants):
            return {"CANCELLED"}
        v = mk.variants[mk.active_variant]
        marker=_selected_marker(v)
        if marker is None:
            return {"CANCELLED"}

        act_name = (v.file or "").strip()
        act = (
            bpy.data.actions.get(act_name) if act_name and act_name != "NONE" else None
        )
        model = _active_model()
        arm = _find_armature(model) if model else None
        if not (act and arm and model):
            return {"CANCELLED"}

        # Assign action to armature
        _assign_action(arm, act)
        _set_scene_effective_fps(context.scene,_action_effective_fps(act))

        # Enable Show Subframes
        context.scene.show_subframe = True

        span = _action_span_frames(act)
        f0 = float(act.get('ska_start_frame',act.frame_range[0]))

        # Jump to marker time
        frame=f0+float(marker['time'])*span
        context.scene.frame_set(math.floor(frame),subframe=frame-math.floor(frame))

        # Show only the matching 3D marker for this variant
        _hide_all_markers(model)
        try:
            vj = int(mk.vis_job)
        except Exception:
            vj = 0
        ska = (
            v.raw_ska or _norm_ska_name(v.file if v.file and v.file != "NONE" else "")
        ).strip()
        if ska:
            obj=_show_marker(model, vj, ska, marker['position'],marker['direction'])
            obj['_sr_marker_index']=min(v.selected_marker,len(_current_markers(v))-1)

        return {"FINISHED"}


class DRS_OT_VariantSetActionFps(bpy.types.Operator):
    bl_description = 'Edit clip timing and playback mode; apply the updated timeline range when confirmed'
    bl_idname = "drs.variant_set_action_fps"
    bl_label = "Edit Action Clip Timing"
    bl_options = {"INTERNAL", "UNDO"}

    mode_key_index: IntProperty(default=-1)  # type: ignore
    variant_index: IntProperty(default=-1)  # type: ignore
    mode: EnumProperty(  # type: ignore
        name="Mode",
        items=[
            (
                "RETIME_BY_FPS",
                "Set FPS (Retime Duration)",
                "Keep frame length fixed and recompute duration",
            ),
            (
                "SET_DURATION_KEEP_FRAMES",
                "Set Duration (Recompute FPS)",
                "Keep frame length fixed and recompute FPS",
            ),
            (
                "SET_FPS_KEEP_DURATION",
                "Set FPS + Keep Duration (Adjust Frames)",
                "Keep duration fixed and recompute integer frame length",
            ),
            (
                "RESET_TO_SCENE",
                "Reset To Scene Fallback",
                "Remove per-action timing metadata and use scene FPS fallback on export",
            ),
        ],
        default="RETIME_BY_FPS",
    )
    fps: FloatProperty(name="FPS", default=24.0, min=0.001, precision=6)  # type: ignore
    duration: FloatProperty(name="Duration (s)", default=1.0, min=0.0001, precision=6)  # type: ignore

    def _resolve_action(self):
        st = _state()
        if not 0 <= self.mode_key_index < len(st.mode_keys):
            return None
        mk = st.mode_keys[self.mode_key_index]
        if not 0 <= self.variant_index < len(mk.variants):
            return None
        v = mk.variants[self.variant_index]
        act_name = (v.file or "").strip()
        if not act_name or act_name == "NONE":
            return None
        return bpy.data.actions.get(act_name)

    def _current_values(self, act: bpy.types.Action) -> tuple[int, float, float]:
        frame_length = _action_span_frames(act)
        fps = _action_effective_fps(act)
        try:
            raw = act.get("original_duration", None)
            duration = float(raw) if raw is not None else (frame_length / max(1e-6, fps))
        except Exception:
            duration = frame_length / max(1e-6, fps)
        return int(max(1, round(frame_length))), float(fps), float(duration)

    def invoke(self, context, _event):
        act = self._resolve_action()
        if act:
            _frames, fps, duration = self._current_values(act)
            self.fps = fps
            self.duration = duration
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "mode")
        if self.mode in {"RETIME_BY_FPS", "SET_FPS_KEEP_DURATION"}:
            layout.prop(self, "fps")
        if self.mode in {"SET_DURATION_KEEP_FRAMES", "SET_FPS_KEEP_DURATION"}:
            layout.prop(self, "duration")

        box = layout.box()
        box.label(text="Rules", icon="INFO")
        box.label(text="FrameLength is integer.")
        box.label(text="FPS = FrameLength / Duration.")
        box.label(text="Changing FPS with fixed FrameLength changes Duration.")

    def execute(self, context):
        act = self._resolve_action()
        if not act:
            self.report({"ERROR"}, "No valid Action selected")
            return {"CANCELLED"}

        frame_length, _cur_fps, _cur_duration = self._current_values(act)

        if self.mode == "RESET_TO_SCENE":
            for key in ("original_fps", "original_duration", "frame_length"):
                try:
                    if key in act:
                        del act[key]
                except Exception:
                    pass

            st = _state()
            _recompute_all_timing_values(st)
            _redraw_ui()
            self.report({"INFO"}, "Action timing metadata cleared (scene fallback active)")
            return {"FINISHED"}

        if self.mode == "RETIME_BY_FPS":
            fps = float(self.fps)
            if fps <= 1e-6:
                self.report({"ERROR"}, "FPS must be greater than zero")
                return {"CANCELLED"}
            duration = frame_length / fps
        elif self.mode == "SET_DURATION_KEEP_FRAMES":
            duration = float(self.duration)
            if duration <= 1e-8:
                self.report({"ERROR"}, "Duration must be greater than zero")
                return {"CANCELLED"}
            fps = frame_length / duration
        else:  # SET_FPS_KEEP_DURATION
            fps = float(self.fps)
            duration = float(self.duration)
            if fps <= 1e-6 or duration <= 1e-8:
                self.report({"ERROR"}, "FPS and Duration must be greater than zero")
                return {"CANCELLED"}
            frame_length = int(max(1, round(duration * fps)))

        try:
            act["frame_length"] = int(frame_length)
            act["original_fps"] = fps
            act["original_duration"] = float(duration)
        except Exception:
            self.report({"ERROR"}, "Failed to write action timing metadata")
            return {"CANCELLED"}

        _set_scene_effective_fps(context.scene, fps)
        st = _state()
        _recompute_all_timing_values(st)
        _redraw_ui()
        self.report(
            {"INFO"},
            f"{act.name}: {int(frame_length)} fr | {float(duration):.6f}s | {float(fps):.6f} fps",
        )
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# UI: Standalone Window Operator
# ---------------------------------------------------------------------------


# Menus for adding abilities with uniqueness
def _available_abilities_for_mode(mode_val: int) -> list[str]:
    st = _state()
    target = int(mode_val)
    present_ids = {(int(m.vis_job), int(m.special_mode)) for m in st.mode_keys}
    out = []
    for name, data in _iter_all_abilities().items():
        # if all comps would be duplicates, we skip
        comps = data.get("components", []) or []
        if not comps:
            continue
        any_new = False
        for c in comps:
            try:
                vis = int(c.get("vis_job_id"))
            except:  # pylint: disable=bare-except
                continue
            if (vis, target) not in present_ids:
                any_new = True
                break
        if any_new:
            out.append(name)
    return sorted(out, key=str.lower)


class DRS_OT_SelectAbility(bpy.types.Operator):
    bl_description = 'Select this gameplay animation mapping'
    bl_idname = "drs.animset_select_ability"
    bl_label = "Select"
    bl_options = {"INTERNAL"}
    index: IntProperty(default=-1)  # type: ignore

    def execute(self, _ctx):
        st = _state()
        if 0 <= self.index < len(st.mode_keys):
            st.active_mode_key = self.index
            return {"FINISHED"}
        return {"CANCELLED"}


class DRS_OT_ChooseMapping(bpy.types.Operator):
    bl_idname='drs.animset_choose_mapping'
    bl_label='Choose Animation'
    bl_description='Search animation mappings in the current mode; unsupported mappings are excluded'
    bl_property='choice'
    choice:EnumProperty(items=_mapping_choices)
    model_key:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    selection_key:StringProperty(options={'HIDDEN','SKIP_SAVE'})

    def invoke(self,context,event):
        model=_active_model()
        if model is None:return {'CANCELLED'}
        self.model_key=_model_key(model);self.selection_key=_mapping_selection_key(_state())
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self,context):
        model=_active_model();st=_state()
        if (model is None or _model_key(model)!=self.model_key or
                _mapping_selection_key(st)!=self.selection_key):
            self.report({'WARNING'},'Animation selection changed; reopen Choose Animation')
            return {'CANCELLED'}
        if self.choice not in {row[0] for row in _mapping_choices(self,context)} or not self.choice.isdigit():
            return {'CANCELLED'}
        return bpy.ops.drs.animset_select_ability(index=int(self.choice))


class DRS_OT_AnimSet_Save(bpy.types.Operator):
    """Write current editor state to the active model's AnimationSet blob."""

    bl_idname = "drs.animset_save"
    bl_label = "Save"
    bl_options = {"INTERNAL"}

    def execute(self, _ctx):
        col = _active_model()
        if not col:
            return {"CANCELLED"}
        if _state().model_key and _state().model_key!=_model_key(col):
            self.report({'WARNING'},"Wait for this model's animations to load")
            return {'CANCELLED'}
        try:_write_state_to_blob(col)
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {"FINISHED"}


class DRS_OT_AnimSet_Reload(bpy.types.Operator):
    """Reload animation set data from the active model's AnimationSet blob."""

    bl_idname = "drs.animset_reload"
    bl_label = "Reload"
    bl_options = {"INTERNAL"}

    def execute(self, _ctx):
        print("Reloading Animation Set from blob...")
        _invalidate_actions_enum()
        col = _active_model()
        if not col:
            return {"CANCELLED"}
        if _state().model_key!=_model_key(col):_poll_editor_refresh()
        _refresh_state_from_blob(col)
        return {"FINISHED"}


# Small helper for drawing variants
def _draw_variant_editor(
    layout, mk_index: int, mk: ModeKeyPG, is_cast: bool = False, is_sle: bool = False,
    separate_phase:bool=False,
):
    vj=int(mk.vis_job) if mk.vis_job else 0
    box = layout.box()
    row = box.row()
    row.label(text="Variants")
    side = row.row(align=True)
    add = side.operator("drs.variant_add", text="", icon="ADD")
    add.index = mk_index
    rem = side.operator("drs.variant_remove", text="", icon="REMOVE")
    rem.index = mk_index

    row = box.row()
    row.template_list(
        "DRS_UL_Variants", "", mk, "variants", mk, "active_variant", rows=2
    )
    assigned=[v for v in mk.variants if _variant_filename(v)]
    total=sum(v.weight for v in assigned)
    if assigned and total!=100:
        box.label(text=f'Total {total}%: '+('animation selection may fail' if total<100 else 'later variants may not play'),icon='INFO')
        box.operator('drs.animset_normalize_chances',text='Normalize to 100%').index=mk_index

    if 0 <= mk.active_variant < len(mk.variants):
        v = mk.variants[mk.active_variant]
        det = box.box()
        det.use_property_split = True
        det.use_property_decorate = False
        det.prop(v, "file", text='Action' if _compact_editor(bpy.context) else 'Animation (SKA)')
        clip = bpy.data.actions.get((v.file or "").strip()) if v.file and v.file != "NONE" else None
        if clip:
            from .ska_editor import draw_clip_settings
            draw_clip_settings(det, bpy.context, clip, v)
        elif v.raw_ska:
            reference=det.column();reference.enabled=False
            reference.prop(v,'raw_ska',text='Clip File')
            det.label(text='SKA not loaded into Blender.',icon='INFO')
            det.label(text='Import Animation Clips to preview it.')
        else:
            det.label(text="Choose an animation to edit its clip settings.", icon="INFO")
        if len(mk.variants)>1 or v.weight!=100 or bpy.context.scene.sr_ska_debug_view:
            det.prop(v, "weight")
        det.prop(v, "allows_ik")
        det.prop(v, "force_no_blend")
        if separate_phase:
            row=det.row(align=True);row.prop(v,'start',text='Range Start');row.prop(v,'end',text='End')

        # --- Marker UI (only if this vis_job requires it) ---
        try:
            vj = int(mk.vis_job)
        except Exception:
            vj = 0

        if _visjob_requires_marker(vj) or v.marker_has or v.markers_empty:
            mbox = box.box()
            markers=_current_markers(v)
            selected=min(v.selected_marker,max(0,len(markers)-1))
            mbox.label(text=f'Marker {selected+1} of {len(markers)}' if markers else 'No Markers')
            mbox.use_property_split = True
            mbox.use_property_decorate = False
            op=mbox.operator('drs.animation_events',text='Edit Markers',icon='KEYFRAME')
            op.mode_index=mk_index;op.variant_index=mk.active_variant
            if markers:mbox.label(text=f'Time: {markers[selected]["time"]:.3f}')

            btn = mbox.row(align=True)
            btn.enabled=bool(markers)
            op = btn.operator("drs.animset_play_range", text="Play Marker", icon="PLAY")
            op.playback_mode = "ONCE"
            op.mode_key_index, op.start, op.end = (
                mk_index,
                0,
                markers[selected]['time'] if markers else 0.,
            )

            op2 = btn.operator(
                "drs.animset_show_marker", text="Display Marker", icon="MARKER_HLT"
            )
            op2.mode_key_index = mk_index
            mbox.operator('drs.animset_save_marker_placement', text='Save Placement',
                          icon='CHECKMARK').mode_key_index = mk_index

        if not is_sle and not is_cast:
            pr = det.row(align=True)
            op = pr.operator("drs.animset_play_range", text="Play", icon="PLAY")
            op.mode_key_index, op.start, op.end = mk_index, float(v.start), float(v.end)

    spec = _visjob_timing_spec(vj, mk.role or "")
    if spec and 0 <= mk.active_variant < len(mk.variants):
        v = mk.variants[mk.active_variant]
        tbox = box.box()
        tbox.label(text="Timing")
        tbox.use_property_split = True
        tbox.use_property_decorate = False

        # ensure timing exists if user switched action late
        if not v.timing_has:
            v.timing_has = True
            v.timing_type = str(spec["animation_type"])
            v.timing_tag_id = int(spec["tag_id"])
            v.timing_is_enter = int(mk.special_mode)
            v.timing_variant_index = mk.active_variant
            _recompute_timing_for_variant(_state(), mk_index, mk.active_variant)
            # Keep the stored/default direction. Merely viewing a mapping is
            # not a direction edit; marker-bearing timings use marker_dir on save.
            v.timing_marker_id = str(animation_file_crc(v.raw_ska or _norm_ska_name(v.file)))  # string

        if bpy.context.scene.sr_ska_debug_view:
            technical = tbox.column()
            technical.enabled = False
            for field, label in (('timing_type','Type'),('timing_tag_id','Tag ID'),
                                 ('timing_is_enter','Mode Selector'),('timing_variant_index','Variant Index'),
                                 ('used_fps','Used FPS'),('timing_marker_id','Animation CRC')):
                technical.prop(v, field, text=label)
        row = tbox.row()
        row.enabled = False
        row.prop(v, "timing_cast_ms", text="Cast (ms)")
        row = tbox.row()
        row.enabled = False
        row.prop(v, "resolve_ms", text="Duration (ms)")
        if not v.marker_has:
            direction=tbox.row(align=True)
            direction.label(text='Direction')
            for i,axis in enumerate('XYZ'):direction.prop(v,'timing_dir',index=i,text=axis)
        op=tbox.operator('drs.animation_events',text='Edit Events',icon='KEYFRAME')
        op.mode_index=mk_index;op.variant_index=mk.active_variant


class DRS_UL_Variants(bpy.types.UIList):
    def draw_item(self, _ctx, layout, _data, item: AnimVariantPG, _icon, _act, _flt):
        row = layout.row(align=True)
        row.label(
            text=item.file if item.file and item.file != "NONE" else "<None>",
            icon="ACTION",
        )
        if len(_data.variants)>1 or item.weight!=100 or _ctx.scene.sr_ska_debug_view:
            row.label(text=f"{int(item.weight)}%")
        row.label(text=f"{item.start:.2f}–{item.end:.2f}")


class DRS_OT_VariantAdd(bpy.types.Operator):
    bl_description = 'Add another animation choice to the selected mapping'
    bl_idname = "drs.variant_add"
    bl_label = "Add Variant"
    bl_options = {"INTERNAL"}
    index: IntProperty(default=-1)  # type: ignore

    def execute(self, _ctx):
        st = _state()
        if not 0 <= self.index < len(st.mode_keys):
            return {"CANCELLED"}
        mk = st.mode_keys[self.index]
        v = mk.variants.add()
        v.weight, v.start, v.end, v.allows_ik, v.file, v.force_no_blend = (
            100,
            0.0,
            1.0,
            True,
            "NONE",
            False,
        )
        # if this vis_job requires a marker, seed defaults now
        try:
            vj = int(mk.vis_job)
        except Exception:
            vj = 0
        if _visjob_requires_marker(vj):
            d = _marker_defaults_for_visjob(vj)
            v.marker_has = True
            v.marker_is_spawn = bool(int(d["is_spawn_animation"]))
            v.marker_time = float(d["time"])
            v.marker_pos = d["position"]
            v.marker_dir = d["direction"]

        mk.active_variant = len(mk.variants) - 1
        _redraw_ui()
        return {"FINISHED"}


class DRS_OT_VariantRemove(bpy.types.Operator):
    bl_description = 'Remove the selected animation choice; keep its Blender Action'
    bl_idname = "drs.variant_remove"
    bl_label = "Remove Variant"
    bl_options = {"INTERNAL"}
    index: IntProperty(default=-1)  # type: ignore

    def execute(self, _ctx):
        st = _state()
        if not 0 <= self.index < len(st.mode_keys):
            return {"CANCELLED"}
        mk = st.mode_keys[self.index]
        i = mk.active_variant
        if 0 <= i < len(mk.variants):
            mk.variants.remove(i)
            mk.active_variant = min(i, len(mk.variants) - 1)
        _redraw_ui()
        return {"FINISHED"}


class DRS_OT_AnimSetNormalizeChances(bpy.types.Operator):
    bl_idname='drs.animset_normalize_chances'
    bl_label='Normalize to 100%'
    bl_description='Convert assigned animation weights to percentage chances totaling 100, retaining their proportions and matching phase chances'
    bl_options={'UNDO','INTERNAL'}
    index:IntProperty(default=-1,options={'HIDDEN'})

    def execute(self,context):
        from sr_impex.utilities.effect_tracks import normalized_chances
        st=_state()
        if not 0<=self.index<len(st.mode_keys):return {'CANCELLED'}
        key=st.mode_keys[self.index]
        variants=[v for v in key.variants if _variant_filename(v)]
        try:chances=normalized_chances([v.weight for v in variants])
        except ValueError as exc:
            self.report({'WARNING'},str(exc));return {'CANCELLED'}
        # Action changes normally sync on the next UI timer. Make this explicit
        # operation safe even when invoked immediately after assigning a clip.
        if key.phase_layout=='SHARED':
            for vi,variant in enumerate(key.variants):
                if variant.file and variant.file!='NONE':
                    _propagate_sle_variant_file(st,self.index,vi,variant.file)
                    _propagate_cast_resolve_variant_file(st,self.index,vi,variant.file)
            _apply_shared_ranges(st,self.index)
        for variant,chance in zip(variants,chances):variant.weight=chance
        _redraw_ui()
        return {'FINISHED'}


class DRS_PT_AnimSetEditorDock(bpy.types.Panel):
    bl_idname = "DRS_PT_AnimSetEditorDock"
    bl_label = "Animation Set Editor"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "DRS Editor"
    bl_order = 20
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, _ctx):
        _draw_editor_ui(self.layout)


class DRS_OT_OpenAnimSetEditorWindow(bpy.types.Operator):
    bl_idname = "drs.open_animset_editor_window"
    bl_label = "Open AnimationSet Editor (Window)"
    bl_description = "Open a dedicated window with the AnimationSet Editor sidebar"
    bl_options = {"REGISTER", "INTERNAL"}

    def execute(self, _context):
        # Preload state if possible (but we open either way)
        col = _active_model()
        if col:
            _refresh_state_from_blob(col)

        # Create new window
        bpy.ops.wm.window_new()
        win = bpy.context.window_manager.windows[-1]

        # Configure the new window: set area to VIEW_3D and open the N-panel
        with bpy.context.temp_override(window=win):
            # Pick first non-statusbar area
            area = next((a for a in win.screen.areas if a.type != "STATUSBAR"), None)
            if not area:
                self.report({"ERROR"}, "No usable area in new window.")
                return {"CANCELLED"}

            area.type = "VIEW_3D"
            space = area.spaces.active
            # Ensure sidebar (N-panel) is visible
            try:
                space.show_region_ui = True
            except Exception:  # pylint: disable=broad-exception-caught
                pass

            # Optional: reduce clutter (hide toolbar)
            try:
                space.show_region_tool_header = False
                space.show_region_toolbar = False
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        return {"FINISHED"}


# ---- Searchable picker operator --------------------------------------------


class AbilityPickItemPG(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty()  # type: ignore
    display_name: bpy.props.StringProperty()  # type: ignore
    description: bpy.props.StringProperty()  # type: ignore
    category: bpy.props.StringProperty(default="")  # type: ignore
    available: bpy.props.BoolProperty(default=True)  # type: ignore
    selected: bpy.props.BoolProperty(default=False)  # type: ignore


class DRS_UL_AbilityPicker(bpy.types.UIList):
    bl_idname = "DRS_UL_AbilityPicker"

    def draw_filter(self, _ctx, layout):
        row = layout.row(align=True)
        row.prop(self, "filter_name", text="", icon="VIEWZOOM")
        row.prop(self, "use_filter_sort_alpha", text="", icon="SORTALPHA", toggle=True)
        row.prop(self, "use_filter_sort_reverse", text="", icon="SORT_ASC", toggle=True)

    def draw_item(
        self, _ctx, layout, _data, item: AbilityPickItemPG, _icon, _active, _flt
    ):
        row = layout.row(align=True)
        row.enabled = bool(getattr(item, "available", True))
        row.prop(item, "selected", text="")
        col = row.column(align=False)
        col.label(text=item.display_name or item.name, icon="ANIM_DATA")
        desc = getattr(item, "description", "")
        self.use_filter_show = True
        if desc:
            sub = col.row()
            sub.enabled = False
            sub.label(text=desc)
        row.label(text=getattr(item, "category", ""), icon="OUTLINER")

    def filter_items(self, _ctx, data, propname):
        items = getattr(data, propname, [])
        flt_flags = [self.bitflag_filter_item] * len(items)

        patt = (self.filter_name or "").lower().strip()
        if patt:
            for i, it in enumerate(items):
                hay = f"{it.name} {it.display_name} {getattr(it, 'description', '')}".lower()
                flt_flags[i] = self.bitflag_filter_item if patt in hay else 0

        flt_neworder = []
        if self.use_filter_sort_alpha:
            order = sorted(range(len(items)), key=lambda i: items[i].name.lower())
            if self.use_filter_sort_reverse:
                order.reverse()
            flt_neworder = order

        return flt_flags, flt_neworder


class DRS_OT_OpenAbilityPicker(bpy.types.Operator):
    bl_description = 'Choose gameplay animation types to add to this model'
    bl_idname = "drs.open_ability_picker"
    bl_label = "Add Ability…"
    bl_options = {"REGISTER", "INTERNAL"}

    items: bpy.props.CollectionProperty(type=AbilityPickItemPG)  # type: ignore
    active_index: bpy.props.IntProperty(default=0)  # type: ignore
    mode: bpy.props.IntProperty(default=0)  # type: ignore

    def _rebuild_items(self, _ctx):
        _fill_picker_items(self.items, self.mode)
        self.active_index = min(max(0, self.active_index), max(0, len(self.items) - 1))

    def invoke(self, context, _event):
        self.mode = _current_mode()
        self._rebuild_items(context)
        return context.window_manager.invoke_props_dialog(self, width=700)

    def draw(self, _context):
        layout = self.layout
        _draw_object_animation_help(layout,_active_top_drsmodel())
        box = layout.box()
        box.template_list(
            "DRS_UL_AbilityPicker", "", self, "items", self, "active_index", rows=12
        )
        row = layout.row()
        row.label(text=f"Target: {_mode_label(self.mode)}")
        row.separator()
        row.label(text="Enter to add", icon="KEYTYPE_KEYFRAME_VEC")

    def execute(self, context):
        # collect all checked items
        selected_names = [
            it.name
            for it in self.items
            if getattr(it, "selected", False) and getattr(it, "available", True)
        ]

        # fallback: if nothing checked, use the active row
        if not selected_names and (0 <= self.active_index < len(self.items)):
            item=self.items[self.active_index]
            if item.available:selected_names = [item.name]

        if not selected_names:
            return {"CANCELLED"}

        any_added = False
        for ability_name in selected_names:
            try:
                res = bpy.ops.drs.modekey_add_ability(
                    "EXEC_DEFAULT", ability=ability_name, mode=int(self.mode)
                )
                any_added = any_added or ("FINISHED" in res)
            except Exception as e:
                self.report({"ERROR"}, f"Failed to add '{ability_name}': {e}")

        # Rebuild list so newly-added abilities disappear from the picker
        try:
            self._rebuild_items(context)
        except Exception:
            pass

        _redraw_ui()
        return {"FINISHED"} if any_added else {"CANCELLED"}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (
    AnimVariantPG,
    ModeKeyPG,
    AnimSetState,
    DRS_OT_AnimSet_InitUnit,
    DRS_OT_AnimSet_ClearAll,
    DRS_OT_AnimSet_Reinit,
    DRS_OT_ModeKey_AddAbility,
    DRS_OT_ModeKey_Remove,
    DRS_OT_PlayRange,
    DRS_OT_ShowMarker,
    DRS_OT_VariantSetActionFps,
    DRS_UL_Variants,
    DRS_OT_VariantAdd,
    DRS_OT_VariantRemove,
    DRS_OT_AnimSetNormalizeChances,
    DRS_OT_SelectAbility,
    DRS_OT_ChooseMapping,
    DRS_OT_AnimSet_Save,
    DRS_OT_AnimSet_Reload,
    DRS_PT_AnimSetEditorDock,
    DRS_OT_OpenAnimSetEditorWindow,
    AbilityPickItemPG,
    DRS_UL_AbilityPicker,
    DRS_OT_OpenAbilityPicker,
    DRS_OT_SaveMarkerPlacement,
)


_classes = (*_classes, *ik_atlas_editor.CLASSES)

def register():
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.drs_anim_state = PointerProperty(type=AnimSetState)
    from . import animation_events_editor
    animation_events_editor.register()
    if _clear_editor_drafts not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_clear_editor_drafts)
    bpy.app.timers.register(_poll_editor_refresh, first_interval=0.5, persistent=True)


def unregister():
    _clear_playback()
    if bpy.app.timers.is_registered(_poll_editor_refresh):bpy.app.timers.unregister(_poll_editor_refresh)
    if _clear_editor_drafts in bpy.app.handlers.load_post:bpy.app.handlers.load_post.remove(_clear_editor_drafts)
    _MODEL_DRAFTS.clear()
    _LOAD_FAILURES.clear()
    from . import animation_events_editor
    animation_events_editor.unregister()
    del bpy.types.WindowManager.drs_anim_state
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
