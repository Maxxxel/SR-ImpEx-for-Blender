from sr_impex.blender.asset_resolution import import_file
import os
from contextvars import ContextVar
from io import BytesIO
import json
import zlib
from os.path import dirname, realpath
from pathlib import Path
from math import radians
import time
import uuid
import hashlib
import subprocess
from struct import pack
from typing import Tuple, List, Dict, Optional, Union
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree
import bpy
from bmesh.ops import (
    triangulate as tri,
    remove_doubles,
    split_edges,
    create_uvsphere,
    create_cone,
)
import bmesh
import numpy as np

from sr_impex.core.message_logger import MessageLogger
from sr_impex.utilities.animation_ids import animation_file_crc, preserve_animation_crc
from sr_impex.utilities.bone_ids import generate_bone_id, resolve_bone_ids
from sr_impex.utilities.skeleton_metadata import (
    SOURCE_NAME, SOURCE_KEY, SOURCE_INDEX, DISPLAY_NAME, EXTRA_WORDS, SUPER_PARENT, RESOURCE_META,
    INV_REF_XYZ, IMPORTED_REST, SOURCE_CHILDREN, SKELETON_VERSION,
    display_bone_name, export_bone_identities, super_parent_matrix,
)
from sr_impex.utilities.drs_material_metadata import METADATA_KEY, capture_metadata, missing_texture_ids, restore_metadata
from sr_impex.utilities.export_naming import isolated_names, names as export_names

from sr_impex.definitions.animation_definitions import AnimationSet, IKAtlas, AnimationTimings, AnimationTiming, TimingVariant, Timing, AnimationMarkerSet, ModeAnimationKey, AnimationSetVariant, AnimationMarker
from sr_impex.definitions.skeleton_definitions import BoneMatrix, DRSBone, JointGroup, CSkSkeleton, CSkSkinInfo, BoneWeight, CDspJointMap, Bone, BoneVertex
from sr_impex.definitions.base_types import Matrix3x3, Vector3, Face, CMatCoordinateSystem, Vector4
from sr_impex.definitions.locator_definitions import SLocator, CDrwLocatorList
from sr_impex.definitions.effect_definitions import EffectSet
from sr_impex.definitions.mesh_definitions import BattleforgeMesh, CDspMeshFile, CGeoMesh, MeshData, Vertex, Texture, LevelOfDetail, EmptyString, Refraction, Flow, Textures, VertexData, Materials, bounds_from_positions, combined_mesh_bounds
from sr_impex.definitions.collision_definitions import CollisionShape, BoxShape, SphereShape, CylinderShape, CGeoAABox, CGeoSphere, CGeoCylinder
from sr_impex.definitions.obb_definitions import CGeoOBBTree, OBBNode
from sr_impex.definitions.resource_definitions import Constraint, DrwResourceMeta
from sr_impex.definitions.enums import InformationIndices
from sr_impex.definitions.drs_definitions import DRS
from sr_impex.definitions.bmg_definitions import BMS
from sr_impex.definitions.ska_definitions import SKA

from sr_impex.blender.transform_utils import (
    ensure_mode,
    parent_under_game_axes,
    create_empty,
    get_conversion_matrix,
)
from sr_impex.blender.drs_material import DRSMaterial
from sr_impex.blender.bmesh_utils import new_bmesh_from_object, edit_bmesh_from_object, new_bmesh
from sr_impex.blender.animation_utils import import_ska_animation
from sr_impex.blender.control_rig import apply_joint_display, build_control_rig
from sr_impex.blender.editors.locator_editor import BLOB_KEY, UID_KEY, blob_to_cdrw
from sr_impex.blender.editors.animation_set_editor import ANIM_BLOB_KEY
from sr_impex.blender.editors.effect_set_editor import (
    effectset_to_blob as _effectset_to_blob,
    blob_to_effectset as _blob_to_effectset,
    EFFECT_BLOB_KEY,
)
from sr_impex.blender.editors.material_flow_editor import _update_alpha_connection, _update_wind_nodes, _update_flow_nodes, _update_parameter_connection, _update_refraction_connection, _update_flu_apply_mask_state, _initialize_ref_env_toggles_from_import

from sr_impex.utilities.ska_utility import get_actions, export_ska
from sr_impex.utilities.helpers import get_collection, verify_collections, abort, copy, build_ska_export_name_map, find_or_create_collection, _norm_ska_key, _resolve_action_from_blob_name

try:
    # when installed as a Blender add-on package
    from sr_impex.definitions.drs_definitions import ExportError
except Exception:
    # fallback when running the files as loose scripts (no package)
    from sr_impex.definitions.drs_definitions import ExportError

TOL_DIGITS = 6  # ~1e-6 (your original rounding)
KD_TOL = 1e-5  # tolerant fallback for welded/shifted verts
MIN_TRIS = 12
MAX_DEPTH = 32

logger = MessageLogger()
resource_dir = dirname(dirname(realpath(__file__))) + "/resources"
_preview_textures = ContextVar('preview_textures', default=None)

ENV_TEXTURE_IDENTIFIER = 1701738100
ENV_TEXTURE_SUFFIX = "_env"
ENV_HELPER_COLLECTION_NAME = "Environment_Collection"
ENV_HELPER_OBJECT_NAME = "Environment_Cubemap"
ENV_HELPER_MATERIAL_NAME = "Environment_Cubemap_Material"
ENV_HELPER_IMAGE_NODE_LABEL = "Environment Cubemap (_env)"

with open(resource_dir + "/bone_versions.json", "r", encoding="utf-8") as f:
    bones_list = json.load(f)

# region General Helper Functions

def persist_locator_blob_on_collection(
    source_collection: bpy.types.Collection, drs_file: "DRS"
) -> dict | None:
    """Create and store the CDrwLocatorList blob (with stable UIDs) on the model collection."""
    if not hasattr(drs_file, "cdrw_locator_list") or drs_file.cdrw_locator_list is None:
        return None
    blob = _cdrw_to_blob(drs_file.cdrw_locator_list)
    if getattr(drs_file,'csk_skeleton',None):
        names={b.identifier:b.name for b in init_bones(drs_file.csk_skeleton)}
        for record in blob['locators']:
            if record['bone_id']>=0:record['bone_name']=names.get(record['bone_id'],'')
    source_collection[BLOB_KEY] = json.dumps(
        blob, separators=(",", ":"), ensure_ascii=False
    )
    return blob


def persist_effect_blob_on_collection(
    source_collection: bpy.types.Collection, drs_file: "DRS"
) -> dict | None:
    """Create and store the EffectSet blob on the model collection."""
    eff = getattr(drs_file, "effect_set", None)
    if eff is None:
        return None
    blob = _effectset_to_blob(eff)
    source_collection[EFFECT_BLOB_KEY] = json.dumps(
        blob, separators=(",", ":"), ensure_ascii=False
    )
    return blob


def _cdrw_to_blob(cdrw_list: "CDrwLocatorList") -> dict:
    """Serialize CDrwLocatorList into the editor's JSON blob format."""

    def _stable_uid(
        class_id: int,
        bone_id: int,
        file_name: str,
        rot9: list[float],
        pos3: list[float],
        record_index: int,
    ) -> str:
        # stable (session-independent) hex UID derived from content at import-time
        key = f"{record_index}|{class_id}|{bone_id}|{file_name}|{','.join(f'{x:.6f}' for x in rot9)}|{','.join(f'{x:.6f}' for x in pos3)}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()

    locs = []
    for record_index, loc in enumerate(cdrw_list.slocators or []):
        rot9 = list(loc.cmat_coordinate_system.matrix.matrix)  # 9 floats
        pos3 = [
            loc.cmat_coordinate_system.position.x,
            loc.cmat_coordinate_system.position.y,
            loc.cmat_coordinate_system.position.z,
        ]
        entry = {
            "uid": _stable_uid(
                int(loc.class_id), int(loc.bone_id), loc.file_name or "", rot9, pos3, record_index
            ),
            "class_id": int(loc.class_id),
            "file": loc.file_name or "",
            "bone_id": int(loc.bone_id),
            "uk_int": (
                int(loc.uk_int)
                if hasattr(loc, "uk_int") and loc.uk_int is not None
                else -1
            ),
            "rot3x3": rot9,
            "pos": pos3,
            "legacy_file_name": loc.legacy_file_name,
        }
        locs.append(entry)

    return {"version": int(cdrw_list.version), "locators": locs}


def _v3_to_list(v) -> list[float]:
    try:
        return [float(v.x), float(v.y), float(v.z)]
    # pylint: disable=broad-exception-caught
    except Exception:
        return [0.0, 0.0, 0.0]


def animset_to_blob(anim: "AnimationSet") -> dict:
    """Serialize drs_definitions.AnimationSet into the editor JSON schema."""
    # Top-level scalars (see AnimationSet fields in drs_definitions)
    blob = {
        "default_run_speed": float(getattr(anim, "default_run_speed", 5.0) or 5.0),
        "default_walk_speed": float(getattr(anim, "default_walk_speed", 2.0) or 2.0),
        "mode_change_type": int(getattr(anim, "mode_change_type", 0) or 0),
        "hovering_ground": int(getattr(anim, "hovering_ground", 0) or 0),
        "fly_bank_scale": float(getattr(anim, "fly_bank_scale", 0.0) or 0.0),
        "fly_accel_scale": float(getattr(anim, "fly_accel_scale", 0.0) or 0.0),
        "fly_hit_scale": float(getattr(anim, "fly_hit_scale", 0.0) or 0.0),
        # Mind the spelling in defs: allign_to_terrain
        "align_to_terrain": int(getattr(anim, "allign_to_terrain", 0) or 0),
        "mode_keys": [],
        "marker_sets": [],
        "ik_transform_words": list(getattr(anim, "uk_ints", [])),
    }

    # ModeAnimationKeys -> Mode Keys (UI)
    for k in getattr(anim, "mode_animation_keys", []) or []:
        variants = []
        for var in getattr(k, "animation_set_variants", []) or []:
            variants.append(
                {
                    "weight": int(getattr(var, "weight", 100) or 0),
                    "start": float(getattr(var, "start", 0.0) or 0.0),
                    "end": float(getattr(var, "end", 1.0) or 1.0),
                    "allows_ik": int(getattr(var, "allows_ik", 0) or 0),
                    "force_no_blend": int(getattr(var, "force_no_blend", 0)),
                    "original_file_name": (getattr(var, "file", "") or ""),
                    "file": (getattr(var, "file", "") or ""),
                }
            )

        blob["mode_keys"].append(
            {
                "vis_job": int(getattr(k, "vis_job", 0) or 0),
                "variants": variants,
                "special_mode": int(getattr(k, "special_mode", 0) or 0),
            }
        )

    # Keep the complete marker array, including classes other than 0/1.
    for ms in getattr(anim, "animation_marker_sets", []) or []:
        filename = getattr(ms, "name", "") or ""
        blob["marker_sets"].append({
            "anim_id": int(ms.anim_id),
            "original_file_name": filename,
            "file": filename,
            "animation_marker_id": str(preserve_animation_crc(ms.animation_marker_id, filename)),
            "markers": [{
                "is_spawn_animation": int(m.is_spawn_animation),
                "time": float(m.time),
                "direction": _v3_to_list(m.direction),
                "position": _v3_to_list(m.position),
            } for m in ms.animation_markers],
        })

    return blob


# --- AnimationTimings <-> Blob ----------------------------------------------


def _timing_direction_to_list(tdir) -> list[float]:
    try:
        return [float(tdir.x), float(tdir.y), float(tdir.z)]
    except Exception:
        return [0.0, 0.0, 0.0]


def animtimings_to_blob(anim_timings) -> list[dict]:
    """Preserve every ordered event; flat fields mirror event 0 for old UIs."""
    out = []
    if not anim_timings:
        return out
    for at in anim_timings.animation_timings:
        entry = {
            "animation_type": int(at.animation_type),
            "animation_tag_id": int(at.animation_tag_id),
            "is_enter_mode": int(at.is_enter_mode_animation),
            "variants": [],
        }
        for var in at.timing_variants:
            events = [{
                "cast_ms": int(t.cast_ms),
                "resolve_ms": int(t.resolve_ms),
                "direction": _timing_direction_to_list(t.direction),
                "animation_marker_id": int(t.animation_marker_id),
            } for t in var.timings]
            first = events[0] if events else {
                "cast_ms": 0, "resolve_ms": 0,
                "direction": [0.0, 0.0, 0.0], "animation_marker_id": 0,
            }
            entry["variants"].append({
                "variant_index": int(var.variant_index), "weight": int(var.weight),
                **first, "timings": events,
            })
        out.append(entry)
    return out


def blob_to_animationtimings(blob) -> "AnimationTimings":
    at_root = AnimationTimings()
    at_root.version = 4
    if 'timing_attribute_words' in blob:
        at_root.struct_v3.unknown = [int(word) for word in blob['timing_attribute_words']]
        at_root.struct_v3.length = len(at_root.struct_v3.unknown) // 2
    at_root.animation_timings = []
    for group in blob.get("timings") or []:
        at = AnimationTiming()
        at.animation_type = int(group.get("animation_type", 0))
        at.animation_tag_id = int(group.get("animation_tag_id", 0))
        at.is_enter_mode_animation = int(group.get("is_enter_mode", 0))
        at.timing_variants = []
        for v in group.get("variants") or []:
            tv = TimingVariant()
            tv.weight = int(v.get("weight", 100))
            tv.variant_index = int(v.get("variant_index", 0))
            events = v["timings"] if "timings" in v else [v]
            tv.timings = []
            for event in events:
                t = Timing()
                t.cast_ms = int(event.get("cast_ms", 0))
                t.resolve_ms = int(event.get("resolve_ms", 0))
                t.animation_marker_id = int(event.get("animation_marker_id", 0))
                t.direction = Vector(event.get("direction") or [0.0, 0.0, 0.0])
                tv.timings.append(t)
            tv.timing_count = len(tv.timings)
            at.timing_variants.append(tv)
        at.variant_count = len(at.timing_variants)
        at_root.animation_timings.append(at)
    at_root.animation_timing_count = len(at_root.animation_timings)
    return at_root


def persist_animset_blob_on_collection(
    source_collection: bpy.types.Collection, drs_file: "DRS"
) -> dict | None:
    """
    Create and store the AnimationSet blob on the model collection.

    Usage right after you've loaded the DRS:
        persist_animset_blob_on_collection(model_collection, drs_file)
    """
    anim = getattr(drs_file, "animation_set", None)
    if anim is None:
        return None
    blob = animset_to_blob(anim)
    try:
        if hasattr(drs_file, "animation_timings") and drs_file.animation_timings:
            blob["timings"] = animtimings_to_blob(drs_file.animation_timings)
            blob['timing_attribute_words'] = list(drs_file.animation_timings.struct_v3.unknown)
        else:
            blob["timings"] = []
    except Exception:
        blob.setdefault("timings", [])
    source_collection[ANIM_BLOB_KEY] = json.dumps(
        blob, separators=(",", ":"), ensure_ascii=False
    )
    return blob


def triangulate(meshes_collection: bpy.types.Collection) -> None:
    for obj in meshes_collection.objects:
        if obj.type == "MESH":
            with new_bmesh_from_object(obj) as bm:
                tri(bm, faces=bm.faces[:])  # pylint: disable=E1111, E1120


def verify_mesh_vertex_count(meshes_collection: bpy.types.Collection) -> bool:
    """Check if the Models are valid for the game. This includes the following checks:
    - Check if the Meshes have more than 32767 Vertices"""
    with new_bmesh() as unified_mesh:
        for obj in meshes_collection.objects:
            if obj.type == "MESH":
                if len(obj.data.vertices) > 32767:
                    logger.log(
                        f"Mesh '{obj.name}' has more than 32767 Vertices. This is not supported by the game.",
                        "Error",
                        "ERROR",
                    )
                    return False
                unified_mesh.from_mesh(obj.data)

        unified_mesh.verts.ensure_lookup_table()
        unified_mesh.verts.index_update()
        remove_doubles(unified_mesh, verts=unified_mesh.verts, dist=1e-6)

        if len(unified_mesh.verts) > 32767:
            logger.log(
                "The unified Mesh has more than 32767 Vertices. This is not supported by the game.",
                "Error",
                "ERROR",
            )
            return False

    return True


def split_meshes_by_uv_islands(meshes_collection: bpy.types.Collection) -> None:
    """Split the Meshes by UV Islands."""
    for obj in meshes_collection.objects:
        if obj.type == "MESH":
            bpy.context.view_layer.objects.active = obj
            with ensure_mode("EDIT"):
                with edit_bmesh_from_object(obj) as bm:
                    # old seams
                    old_seams = [e for e in bm.edges if e.seam]
                    # unmark
                    for e in old_seams:
                        e.seam = False
                    # mark seams from uv islands
                    bpy.ops.mesh.select_all(action="SELECT")
                    bpy.ops.uv.select_all(action="SELECT")
                    bpy.ops.uv.seams_from_islands()
                    seams = [e for e in bm.edges if e.seam]
                    # split on seams
                    split_edges(bm, edges=seams)  # pylint: disable=E1120
                    # re instate old seams.. could clear new seams.
                    for e in old_seams:
                        e.seam = True


def set_origin_to_world_origin(meshes_collection: bpy.types.Collection) -> None:
    cursor=bpy.context.scene.cursor.location.copy()
    bpy.context.scene.cursor.location=(0.,0.,0.)
    for obj in meshes_collection.objects:
        if obj.type == "MESH":
            # Set the object's active scene to the current scene
            bpy.context.view_layer.objects.active = obj
            # Select the object
            obj.select_set(True)
            # Set the origin to the world origin (0, 0, 0)
            bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
            # Deselect the object
            obj.select_set(False)
    # Move the cursor back to the world origin
    bpy.context.scene.cursor.location=cursor


def bake_export_mesh_coordinates(context, meshes_collection):
    """Bake export copies into game space, including mesh rotation and scale.

    Moving an origin alone does not bake object transforms. Both render streams
    and the OBB builder consume raw mesh coordinates, so they need the same bake.
    """
    context.view_layer.update()
    transforms=[]
    for obj in meshes_collection.objects:
        if obj.type!='MESH':continue
        matrix=obj.matrix_world.copy()
        parent=obj.parent
        while parent:
            if parent.name.startswith('GameOrientation'):
                matrix=parent.matrix_world.inverted_safe() @ matrix
                break
            parent=parent.parent
        transforms.append((obj,matrix))
    for obj,matrix in transforms:
        obj.data.transform(matrix)
        obj.data.update()


def get_bb(obj) -> Tuple[Vector3, Vector3]:
    """Get the Bounding Box of an Object. Returns the minimum and maximum Vector of the Bounding Box."""
    return bounds_from_positions(vertex.co for vertex in obj.data.vertices) if obj.type == "MESH" else bounds_from_positions(())


def create_new_bf_scene(scene_type: str, collision_support: bool, model_name: str = ''):
    # Create the main collection with a name based on the scene type.
    main_collection_name = 'DRSModel_'+(model_name or f"{scene_type}_CHANGENAME")
    main_collection = bpy.data.collections.new(main_collection_name)
    bpy.context.scene.collection.children.link(main_collection)

    # Create and link the Meshes_Collection.
    meshes_collection = bpy.data.collections.new("Meshes_Collection")
    main_collection.children.link(meshes_collection)

    if collision_support:
        # Create the CollisionShapes_Collection and its subcollections.
        collision_collection = bpy.data.collections.new("CollisionShapes_Collection")
        main_collection.children.link(collision_collection)

        boxes_collection = bpy.data.collections.new("Boxes_Collection")
        collision_collection.children.link(boxes_collection)

        spheres_collection = bpy.data.collections.new("Spheres_Collection")
        collision_collection.children.link(spheres_collection)

        cylinders_collection = bpy.data.collections.new("Cylinders_Collection")
        collision_collection.children.link(cylinders_collection)

    # Add the empty object to the main collection.
    create_empty(main_collection)

    # Modern DRS materials are created by the Material Editor. The bundled
    # legacy .blend asset library is not needed for a new model.
    return main_collection


def get_base_transform(coord_system) -> Matrix:
    rotation_flat = coord_system.matrix.matrix  # Expects 9 elements (flattened 3x3)
    position = coord_system.position  # Expected to have attributes x, y, z

    rot_mat = Matrix(
        (
            (rotation_flat[0], rotation_flat[1], rotation_flat[2], 0.0),
            (rotation_flat[3], rotation_flat[4], rotation_flat[5], 0.0),
            (rotation_flat[6], rotation_flat[7], rotation_flat[8], 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
    )
    transform = rot_mat.copy()
    transform.translation = Vector((position.x, position.y, position.z))
    return transform


def get_base_transform_transposed(coord_system) -> Matrix:
    rotation_flat = coord_system.matrix.matrix
    position = coord_system.position

    rot_mat = Matrix(
        (
            (rotation_flat[0], rotation_flat[1], rotation_flat[2]),
            (rotation_flat[3], rotation_flat[4], rotation_flat[5]),
            (rotation_flat[6], rotation_flat[7], rotation_flat[8]),
        )
    )

    # This swaps the rows and columns to correct the orientation
    rot_mat.transpose()

    # Now, build the full 4x4 matrix
    transform = rot_mat.to_4x4()
    transform.translation = Vector((position.x, position.y, position.z))

    return transform


def load_static_bms_module(
    file_name: str, dir_name: str, parent_collection: bpy.types.Collection
):
    # if filename has .module extension replace it with bms
    if file_name.endswith(".module"):
        file_name = file_name.replace(".module", ".bms")
    bms_path=import_file(dir_name,file_name)
    dir_name=os.path.dirname(bms_path)
    bms_file: BMS = BMS().read(bms_path)

    if bms_file.state_based_mesh_set is None:
        logger.log(
            f"Warning [load_static_bms_module]: State-based mesh set not found in {file_name}.",
            "Warning",
            "WARNING",
        )
        return None

    # StateBasedMeshSet has MeshStates and DestructionStates
    mesh_state_collection = find_or_create_collection(
        parent_collection, "Destructible_Meshes"
    )

    # We shall have only one State Mesh
    if bms_file.state_based_mesh_set.num_mesh_states > 1:
        logger.log(
            f"Warning [load_static_bms_module]: Multiple state meshes found in {file_name}. Only initial state 0 will be imported.",
            "Warning",
            "WARNING",
        )

    for mesh_state in bms_file.state_based_mesh_set.mesh_states:
        if mesh_state.state_id != 0 or mesh_state.version != 1 or not mesh_state.resource_file:
            continue
        drs_file = DRS().read(import_file(dir_name, mesh_state.drs_file))
        mesh_object, _ = create_mesh_object(
            drs_file, 0, dir_name, f"State_{mesh_state.state_num}", None
        )
        setup_material_parameters(mesh_object, drs_file, 0)
        mesh_state_collection.objects.link(mesh_object)
        from sr_impex.utilities.asset_package import tag_mesh
        tag_mesh(mesh_object,import_file(dir_name,mesh_state.drs_file),mesh_object.name,0)
        mesh_object['_sr_module_preview']=True
        return mesh_object


def load_animated_bms_module(
    file_name: str,
    dir_name: str,
    parent_collection: bpy.types.Collection,
    smooth_animation,
):
    # if filename has .module extension replace it with bms
    if file_name.endswith(".module"):
        file_name = file_name.replace(".module", ".bms")
    bms_path=import_file(dir_name,file_name)
    dir_name=os.path.dirname(bms_path)
    bms_file: BMS = BMS().read(bms_path)

    if bms_file.state_based_mesh_set is None:
        logger.log(
            f"Warning [load_animated_bms_module]: State-based mesh set not found in {file_name}.",
            "Warning",
            "WARNING",
        )
        return None

    # StateBasedMeshSet has MeshStates and DestructionStates
    mesh_state_collection = find_or_create_collection(parent_collection, "State_Meshes")

    # We shall have only one State Mesh
    if bms_file.state_based_mesh_set.num_mesh_states > 1:
        logger.log(
            f"Warning [load_animated_bms_module]: Multiple state meshes found in {file_name}. Only initial state 0 will be imported.",
            "Warning",
            "WARNING",
        )

    for mesh_state in bms_file.state_based_mesh_set.mesh_states:
        if mesh_state.state_id != 0 or mesh_state.version != 1 or not mesh_state.resource_file:
            continue
        drs_file = DRS().read(import_file(dir_name, mesh_state.drs_file))
        armature_object, bone_list = setup_armature(
            mesh_state_collection, drs_file, "Locator_Wheel_"
        )
        if armature_object:armature_object['_sr_external_preview_rig']=True
        mesh_object, _ = create_mesh_object(
            drs_file, 0, dir_name, f"State_{mesh_state.state_num}", armature_object
        )
        setup_material_parameters(mesh_object, drs_file, 0)
        mesh_state_collection.objects.link(mesh_object)
        from sr_impex.utilities.asset_package import tag_mesh
        tag_mesh(mesh_object,import_file(dir_name,mesh_state.drs_file),mesh_object.name,0)
        mesh_object['_sr_module_preview']=True

        # We need to parent the Mesh_object under the ArmatureObject
        if armature_object is not None:
            mesh_object.parent = armature_object
            mesh_object.matrix_parent_inverse.identity()

        if drs_file.animation_set is not None and armature_object is not None:
            with ensure_mode("POSE"):
                for animation_key in drs_file.animation_set.mode_animation_keys:
                    for variant in animation_key.animation_set_variants:
                        ska_file: SKA = SKA().read(import_file(dir_name, variant.file))
                        # Create the Animation
                        import_ska_animation(
                            ska_file,
                            armature_object,
                            bone_list,
                            variant.file,
                            smooth_animation,
                            file_name,
                            map_collection=parent_collection,
                        )

        return armature_object


def load_turret_animation(
    file_name: str,
    dir_name: str,
    armature_object: bpy.types.Object,
    bone_list: List[DRSBone],
    smooth_animation,
):
    ska_file: SKA = SKA().read(import_file(dir_name, file_name))
    # Create the Animation
    import_ska_animation(
        ska_file,
        armature_object,
        bone_list,
        file_name,
        smooth_animation,
        file_name,
        map_collection=(
            None
            if armature_object is None
            else (
                armature_object.users_collection[0]
                if armature_object.users_collection
                else None
            )
        ),
    )


def process_slocator_import(
    slocator: SLocator,
    source_collection: bpy.types.Collection,
    bone_list: List[DRSBone],
    armature_object: bpy.types.Object,
    dir_name: str,
    smooth_animation,
):
    locator_object: Union[bpy.types.Object, None] = None

    # Build stable UID EXACTLY like _cdrw_to_blob
    rot9 = list(slocator.cmat_coordinate_system.matrix.matrix)
    pos3 = list(slocator.cmat_coordinate_system.position.xyz)

    key = f"{int(slocator.class_id)}|{int(slocator.bone_id)}|{slocator.file_name or ''}|{','.join(f'{x:.6f}' for x in rot9)}|{','.join(f'{x:.6f}' for x in pos3)}"
    stable_uid = hashlib.sha1(key.encode("utf-8")).hexdigest()

    # Convert locator local transform
    local_offset = Vector(slocator.cmat_coordinate_system.position.xyz)
    local_rot = Matrix(slocator.cmat_coordinate_system.matrix.math_matrix)

    # Default world transform (used if no bone is attached)
    world_loc = local_offset.copy()
    world_rot = local_rot.copy()

    # Depending on the Type we create a Marker or load a drs-file or ska-file
    if slocator.class_id == 1 and slocator.file_name_length > 0:
        locator_object = load_static_bms_module(
            slocator.file_name, dir_name, source_collection
        )
    elif slocator.class_id == 5:
        locator_object = load_animated_bms_module(
            slocator.file_name,
            dir_name,
            source_collection,
            smooth_animation,
        )
    elif slocator.class_id == 3 and slocator.file_name_length > 0:
        load_turret_animation(
            slocator.file_name,
            dir_name,
            armature_object,
            bone_list,
            smooth_animation,
        )
        return
    else:
        if slocator.file_name.lower().endswith(".fxb"):
            try:
                effects_dir = dir_name
                while True:
                    parent_dir = os.path.dirname(effects_dir)
                    if os.path.basename(effects_dir).lower() == "gfx":
                        effects_dir = os.path.join(parent_dir, "gfx", "effects")
                        break
                    if parent_dir == effects_dir:
                        # Reached the root without finding 'gfx'
                        raise FileNotFoundError(
                            "Could not find 'gfx' directory in path."
                        )
                    effects_dir = parent_dir
            except Exception as e:  # pylint: disable=broad-except
                print(
                    f"Warning [process_slocator_import]: Could not load effect {slocator.file_name}: {e}"
                )
        # Create visual sphere for locator
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.1, location=(0, 0, 0))
        locator_object = bpy.context.object
        locator_object.name = f"Locator_{slocator.class_type}"
        source_collection.objects.link(locator_object)
        bpy.context.collection.objects.unlink(locator_object)

        # If this is an FXB effect, try to load and visualize it
        # if slocator.file_name.lower().endswith('.fxb') and locator_object:
        #     try:
        #         fxb_path = os.path.join(effects_dir, slocator.file_name)
        #         effect_obj = load_fxb_effect(
        #             fxb_path,
        #             locator_object,
        #             effect_name=os.path.splitext(slocator.file_name)[0]
        #         )
        #         if effect_obj:
        #             logger.log(
        #                 f"Loaded FXB effect: {slocator.file_name}",
        #                 "Info",
        #                 "INFO"
        #             )
        #     except Exception as fx_error:
        #         logger.log(
        #             f"Could not visualize FXB effect {slocator.file_name}: {fx_error}",
        #             "Warning",
        #             "WARNING"
                # )

    if not locator_object and slocator.class_id != 3:
        logger.log(
            f"Warning [process_slocator_import]: Locator object for {slocator.class_type} not found, file: {slocator.file_name}."
        )
        return

    # Assign stable UID so GUI can match object <-> blob directly
    locator_object[UID_KEY] = stable_uid

    if slocator.bone_id >= 0:
        bone = next((b for b in bone_list if b.identifier == slocator.bone_id), None)
        if bone:
            bone_name = bone.name
            locator_object.parent = armature_object
            locator_object.parent_type = "BONE"
            locator_object.parent_bone = bone_name
            locator_object.matrix_parent_inverse.identity()
            locator_object.location = local_offset
            locator_object.rotation_mode = "QUATERNION"
            locator_object.rotation_quaternion = local_rot.to_quaternion()
        else:
            print(
                f"Warning [process_slocator_import]: Locator bone_id {slocator.bone_id} not found."
            )
            locator_object.parent = None
            locator_object.location = world_loc
            locator_object.rotation_mode = "QUATERNION"
            locator_object.rotation_quaternion = world_rot.to_quaternion()
    else:
        # Apply transform to sphere
        locator_object.location = world_loc
        locator_object.rotation_mode = "QUATERNION"
        locator_object.rotation_quaternion = world_rot.to_quaternion()


def export_meshset_state(meshset_collection: bpy.types.Collection, state_type: str = "S0") -> bpy.types.Collection:
    """
    Get the collection for a specific state from a MeshSet for export.

    Args:
        meshset_collection: The MeshSet_N collection
        state_type: State type to export (e.g., 'S0', 'S2')

    Returns:
        The state collection, or None if not found
    """
    # Find States_Collection (may have suffix)
    states_col = None
    for child in meshset_collection.children:
        if child.name.startswith("States_Collection"):
            states_col = child
            break

    if not states_col:
        return None

    # Find target state collection
    for col in states_col.children:
        if col.get("state_type") == state_type:
            return col

    return None


def save_image_copy_as_png(img: bpy.types.Image, output_path: str, file_ending: str = None) -> None:
    """Save a temporary RGBA copy, preserving independent data-map channels.

    Never change the artist image's filepath, format, alpha mode or pixels.
    Parameter maps loaded from DDS need the same copy path as generated maps.
    """
    width, height = map(int, img.size[:])
    if width <= 0 or height <= 0:
        raise RuntimeError("Invalid image size")
    pixels = np.empty(width * height * 4, dtype=np.float32)
    img.pixels.foreach_get(pixels)
    temporary = bpy.data.images.new("__drs_png_copy__", width=width, height=height,
                                    alpha=True, float_buffer=False)
    try:
        temporary.colorspace_settings.name = img.colorspace_settings.name
        temporary.alpha_mode = 'CHANNEL_PACKED'
        temporary.file_format = 'PNG'
        temporary.pixels.foreach_set(pixels)
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        temporary.save(filepath=os.path.abspath(output_path))
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("PNG was not created")
    finally:
        bpy.data.images.remove(temporary)


def _extract_cubemap_faces_to_pngs(
    img: bpy.types.Image, temp_dir: str, base_tag: str
) -> dict[str, str]:
    width, height = int(img.size[0]), int(img.size[1])
    if width <= 0 or height <= 0:
        raise RuntimeError("Invalid cubemap source image size.")

    face_size = 0
    layout = None

    # Canonical game face order (Y-up convention):
    # +X, -X, +Y, -Y, +Z, -Z
    canonical_face_order = ("posx", "negx", "posy", "negy", "posz", "negz")

    # Blender typically exposes cubemap DDS as a 2D strip. Accept both:
    # - top->down (1x6): +X, -X, +Y, -Y, +Z, -Z
    # - left->right (6x1): +X, -X, +Y, -Y, +Z, -Z
    if width == height * 6:
        face_size = height
        layout = "left_to_right"
    elif height == width * 6:
        face_size = width
        layout = "top_to_down"
    elif width % 4 == 0 and height % 3 == 0 and (width // 4) == (height // 3):
        face_size = width // 4
        layout = "cross_4x3"
    else:
        raise RuntimeError(
            "Unsupported cubemap layout. Expected 6x1 strip, 1x6 strip, or 4x3 cross."
        )

    pixel_count = width * height * 4
    src = np.empty(pixel_count, dtype=np.float32)
    img.pixels.foreach_get(src)
    src = src.reshape((height, width, 4))

    # texassemble face order: +X -X +Y -Y +Z -Z
    face_positions: dict[str, tuple[int, int]] = {}
    if layout == "left_to_right":
        face_positions = {
            face: (idx, 0)
            for idx, face in enumerate(canonical_face_order)
        }
    elif layout == "top_to_down":
        face_positions = {
            face: (0, idx)
            for idx, face in enumerate(canonical_face_order)
        }
    else:
        # Cross layout (top-left origin):
        #        +Y
        #   -X   +Z   +X   -Z
        #        -Y
        face_positions = {
            "posx": (2, 1),
            "negx": (0, 1),
            "posy": (1, 0),
            "negy": (1, 2),
            "posz": (1, 1),
            "negz": (3, 1),
        }

    os.makedirs(temp_dir, exist_ok=True)
    out_paths: dict[str, str] = {}

    for face_name, (col, row_top) in face_positions.items():
        x0 = col * face_size
        # Blender pixel arrays are bottom-up; convert from top-origin row index.
        y0 = height - (row_top + 1) * face_size
        patch = src[y0 : y0 + face_size, x0 : x0 + face_size, :]

        face_img = bpy.data.images.new(
            name=f"__tmp_env_{face_name}_{base_tag}",
            width=face_size,
            height=face_size,
            alpha=True,
            float_buffer=False,
        )
        try:
            face_img.alpha_mode = "STRAIGHT"
            face_img.file_format = "PNG"
            face_img.pixels.foreach_set(patch.reshape(-1))
            face_img.update()

            out_path = os.path.join(temp_dir, f"{base_tag}_{face_name}.png")
            face_img.save(filepath=os.path.abspath(out_path))
            out_paths[face_name] = out_path
        finally:
            try:
                bpy.data.images.remove(face_img, do_unlink=True)
            except Exception:
                pass

    return out_paths


def _convert_cubemap_image_to_dds(
    img: bpy.types.Image,
    output_filename: str,
    folder_path: str,
    mip_arg: str,
) -> tuple[int, str, str]:
    temp_dir = os.path.join(resource_dir, "temp")
    tag = f"{output_filename}_{uuid.uuid4().hex[:8]}"
    final_output_path = os.path.join(folder_path, output_filename + ".dds")

    face_files: list[str] = []
    face_dds_files: list[str] = []
    try:
        faces = _extract_cubemap_faces_to_pngs(img, temp_dir, tag)
        face_files = list(faces.values())

        texassemble_exe = os.path.join(resource_dir, "texassemble.exe")
        if not os.path.exists(texassemble_exe):
            return (1, "", "texassemble.exe not found in resources folder.")

        texconv_exe = os.path.join(resource_dir, "texconv.exe")
        if not os.path.exists(texconv_exe):
            return (1, "", "texconv.exe not found in resources folder.")

        # Compress each face to DDS first. Assembling DDS faces directly keeps
        # cubemap dimensionality and avoids flattening back into a 2D strip.
        for face_name in ("posx", "negx", "posy", "negy", "posz", "negz"):
            face_png = faces[face_name]
            face_base = os.path.splitext(os.path.basename(face_png))[0]
            face_dds = os.path.join(temp_dir, face_base + ".dds")

            texconv_face_args = [
                texconv_exe,
                "-ft",
                "dds",
                "-f",
                "DXT5",
                "-m",
                mip_arg,
                "-if",
                "FANT",
                "-dx9",
                "-y",
                "-o",
                temp_dir,
                face_png,
            ]

            face_res = subprocess.run(
                texconv_face_args,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                shell=False,
            )
            if face_res.returncode != 0 or not os.path.exists(face_dds):
                return (
                    face_res.returncode,
                    face_res.stdout,
                    f"texconv face conversion failed ({face_name}): {face_res.stderr}",
                )
            face_dds_files.append(face_dds)

        assemble_args = [
            texassemble_exe,
            "cube",
            # texassemble rejects DDS inputs with mip chains unless explicitly stripped.
            "-stripmips",
            "-y",
            "-o",
            final_output_path,
            *face_dds_files,
        ]

        assemble_res = subprocess.run(
            assemble_args,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            shell=False,
        )
        if assemble_res.returncode != 0 or not os.path.exists(final_output_path):
            return (
                assemble_res.returncode,
                assemble_res.stdout,
                f"texassemble failed: {assemble_res.stderr}",
            )
        return (0, assemble_res.stdout, assemble_res.stderr)
    finally:
        for face_file in face_files:
            try:
                if os.path.exists(face_file):
                    os.remove(face_file)
            except Exception:
                pass
        for face_dds in face_dds_files:
            try:
                if os.path.exists(face_dds):
                    os.remove(face_dds)
            except Exception:
                pass


def convert_image_to_dds(
    img: bpy.types.Image,
    output_filename: str,
    folder_path: str,
    dxt_format: str = "DXT5",
    extra_args: list[str] = None,
    file_ending: str = None,
    mip_maps: str = "auto",
):
    # Create a temporary PNG file in the system temporary directory
    # temp_dir = tempfile.gettempdir()
    # We will use the addonbs temp directory instead
    temp_dir = os.path.join(resource_dir, "temp")
    temp_filename = output_filename + ".png"
    temp_filename = temp_filename.strip('"').strip("'")
    temp_path = os.path.join(temp_dir, temp_filename)
    
    # texconv -m semantics:
    # - auto -> 0 (all levels),
    # - none -> 1 (top level only),
    # - numeric -> clamp per image to avoid requesting more levels than possible.
    mip_setting = str(mip_maps or "auto").strip().lower()
    if mip_setting == "none":
        mip_arg = "1"
    elif mip_setting == "auto":
        mip_arg = "0"
    elif mip_setting.isdigit():
        selected_max = max(1, int(mip_setting))
        width, height = getattr(img, "size", (0, 0))
        max_dim = max(int(width), int(height))
        possible_levels = max_dim.bit_length() if max_dim > 0 else 1
        mip_arg = str(min(selected_max, possible_levels))
    else:
        mip_arg = "0"

    if file_ending == ENV_TEXTURE_SUFFIX:
        return _convert_cubemap_image_to_dds(img, output_filename, folder_path, mip_arg)

    try:
        save_image_copy_as_png(img, temp_path, file_ending)
    except RuntimeError as e:
        logger.log(
            f"Failed to save image {output_filename} as PNG: {e}",
            "Error",
            "ERROR",
        )
        return (1, "", f"Failed to save image as PNG: {e}")

    # Build the argument list for texconv.exe
    texconv_exe = os.path.join(resource_dir, "texconv.exe")


    args = [texconv_exe, "-ft", "dds", "-f", dxt_format, "-m", mip_arg, "-if", "FANT", "-dx9", "-pow2"]

    if extra_args:
        args.extend(extra_args)

    args.extend(
        [
            "-y",
            "-o",
            folder_path,
            temp_path,
        ]
    )

    final_cmd = subprocess.list2cmdline(args)

    try:
        result = subprocess.run(
            args,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            shell=False,
        )
    except Exception as e:  # pylint: disable=broad-except
        logger.log(
            f"Failed to run texconv.exe for {output_filename}: {e}. Command: {final_cmd}",
            "Error",
            "ERROR",
        )
        return (1, "", f"Failed to run texconv.exe: {e}")

    # Construct the expected output DDS file path.
    output_path = os.path.join(folder_path, output_filename + ".dds")

    # An older file must not hide a failed conversion.
    ret_code = result.returncode
    if ret_code == 0 and not os.path.exists(output_path):
        ret_code = 1

    # Clean up the temporary PNG file.
    if os.path.exists(temp_path):
        os.remove(temp_path)

    return (ret_code, result.stdout, result.stderr)


def compute_texture_key(image):
    # Check if image is valid
    if image is None:
        raise ValueError("Image is None")

    # Force Blender to update image data if necessary
    image.update()

    pixels = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return hashlib.md5(pixels).hexdigest()


def get_cache_for_type(file_ending: str) -> dict:
    return export_names().conversions.setdefault(file_ending,{})


def get_converted_texture(
    img: bpy.types.Image,
    model_name: str,
    mesh_index: int,
    folder_path: str,
    file_ending: str = "_col",
    dxt_format: str = "DXT5",
    extra_args: list[str] = None,
    mip_maps: str = "auto",
    preferred_name: str = None,
):
    # Select the appropriate cache based on the file ending.
    cache = get_cache_for_type(file_ending)
    content_key = (compute_texture_key(img), tuple(img.size), img.colorspace_settings.name,
                   file_ending, dxt_format, tuple(extra_args or ()), str(mip_maps))
    key = (content_key, os.path.abspath(folder_path), preferred_name)

    # print(f"Generating Key for {model_name} {file_ending}: {key}")
    if key in cache and (Path(folder_path) / (cache[key] if cache[key].lower().endswith('.dds') else cache[key]+'.dds')).is_file():
        # print(f"Found {model_name} {file_ending} in cache: {cache[key]}")
        # Texture already converted, reuse the existing DDS file path.
        return cache[key]

    from sr_impex.utilities.export_naming import names
    texture_name = names().texture(folder_path, model_name, file_ending,
                                   ('pixels', content_key), preferred_name)

    # Call your conversion function (make sure convert_image_to_dds is defined and available)
    try:
        preview = _preview_textures.get()
        dds_file = Path(folder_path) / (texture_name if texture_name.lower().endswith('.dds') else texture_name + '.dds')
        dds_file.parent.mkdir(parents=True, exist_ok=True)
        cached = (preview[1].get(content_key) or preview[0].get(content_key)) if preview is not None else None
        if cached is not None:
            dds_file.write_bytes(cached)
        else:
            ret_code, _, stderr = convert_image_to_dds(
                img, dds_file.stem, str(dds_file.parent), dxt_format, extra_args, file_ending, mip_maps
            )
            if ret_code != 0:
                logger.log(
                    f"Conversion failed for {model_name}'s {file_ending} map: {stderr}",
                    "Error",
                    "ERROR",
                )
                return None
        if preview is not None:
            preview[1][content_key] = cached if cached is not None else dds_file.read_bytes()
    except Exception as e:
        logger.log(
            f"Exception during conversion for {model_name}'s {file_ending} map: {e}",
            "Error",
            "ERROR",
        )
        return None

    # Assume the DDS file is generated as <texture_name>.dds in folder_path.
    try:
        dds_path = os.path.join(texture_name)
    except Exception as e:
        logger.log(
            f"Failed to construct DDS path for {model_name}'s {file_ending} map: {e}",
            "Error",
            "ERROR",
        )
        return None
    cache[key] = dds_path
    return dds_path


def find_environment_texture_name_in_drs(drs_file: DRS) -> Optional[str]:
    cdsp = getattr(drs_file, "cdsp_mesh_file", None)
    if cdsp is None:
        return None

    for mesh in cdsp.meshes or []:
        textures = getattr(getattr(mesh, "textures", None), "textures", []) or []
        for texture in textures:
            if int(getattr(texture, "identifier", 0)) == ENV_TEXTURE_IDENTIFIER:
                name = (getattr(texture, "name", "") or "").strip()
                if name:
                    return name
    return None


def _resolve_env_texture_path(dir_name: str, texture_name: str) -> str:
    base_name = (texture_name or "").strip()
    if not base_name:
        return os.path.join(dir_name, "")

    names_to_try = [base_name]
    if not os.path.splitext(base_name)[1]:
        names_to_try.append(base_name + ".dds")

    for name in names_to_try:
        candidate = os.path.join(dir_name, name)
        if os.path.exists(candidate):
            return candidate

    for name in names_to_try:
        candidate = os.path.join(dir_name, os.path.basename(name))
        if os.path.exists(candidate):
            return candidate

    return import_file(dir_name,names_to_try[-1],required=False)


def _get_or_create_environment_material(image: Optional[bpy.types.Image] = None) -> bpy.types.Material:
    material = bpy.data.materials.get(ENV_HELPER_MATERIAL_NAME)
    if material is None:
        material = bpy.data.materials.new(ENV_HELPER_MATERIAL_NAME)

    material.use_nodes = True
    nt = material.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (500, 0)
    emission = nt.nodes.new("ShaderNodeEmission")
    emission.location = (260, 0)
    image_node = nt.nodes.new("ShaderNodeTexImage")
    image_node.location = (-20, 0)
    image_node.label = ENV_HELPER_IMAGE_NODE_LABEL
    image_node.name = ENV_HELPER_IMAGE_NODE_LABEL
    image_node.interpolation = "Linear"
    image_node.extension = "EXTEND"
    if image is not None:
        image_node.image = image

    nt.links.new(image_node.outputs["Color"], emission.inputs["Color"])
    nt.links.new(emission.outputs["Emission"], out_node.inputs["Surface"])
    material.use_backface_culling = False
    return material


def _compute_collection_world_bounds(
    source_collection: bpy.types.Collection,
) -> tuple[Optional[Vector], Optional[Vector]]:
    min_corner: Optional[Vector] = None
    max_corner: Optional[Vector] = None

    for obj in source_collection.all_objects:
        if obj.type != "MESH":
            continue
        for corner in obj.bound_box:
            world_pos = obj.matrix_world @ Vector(corner)
            if min_corner is None:
                min_corner = world_pos.copy()
                max_corner = world_pos.copy()
            else:
                min_corner.x = min(min_corner.x, world_pos.x)
                min_corner.y = min(min_corner.y, world_pos.y)
                min_corner.z = min(min_corner.z, world_pos.z)
                max_corner.x = max(max_corner.x, world_pos.x)
                max_corner.y = max(max_corner.y, world_pos.y)
                max_corner.z = max(max_corner.z, world_pos.z)

    return min_corner, max_corner


def _ensure_environment_helper_collection(
    source_collection: bpy.types.Collection,
) -> bpy.types.Collection:
    existing = get_collection(source_collection, ENV_HELPER_COLLECTION_NAME)
    if existing is not None:
        return existing
    return find_or_create_collection(source_collection, ENV_HELPER_COLLECTION_NAME)


def _apply_env_preview_uv_layout(
    mesh_data: bpy.types.Mesh,
    image: bpy.types.Image,
) -> None:
    if mesh_data is None or image is None:
        return

    width, height = int(image.size[0]), int(image.size[1])
    if width <= 0 or height <= 0:
        return

    canonical_order = ("posx", "negx", "posy", "negy", "posz", "negz")
    # Inward-facing cube winding changes loop order relative to our corner tuple,
    # which can rotate each tile by 90 degrees in preview. Keep this explicit and
    # face-key based so it can be tuned per face if needed.
    uv_rotation_steps_by_face = {
        "posx": 1,
        "negx": 1,
        "posy": 0,
        "negy": 3,
        "posz": 1,
        "negz": 1,
    }

    # Resolve input strip layout from image dimensions.
    layout = None
    if width == height * 6:
        layout = "left_to_right"
    elif height == width * 6:
        layout = "top_to_down"
    else:
        # Unsupported preview layout (e.g. cross); leave UVs untouched.
        return

    if not mesh_data.uv_layers:
        mesh_data.uv_layers.new(name="EnvPreviewUV")

    uv_layer = mesh_data.uv_layers.active.data
    # Convert Blender-facing normals into game space before face-key selection,
    # so preview mapping respects the Y-up game convention.
    blender_to_game = get_conversion_matrix(invert=True).to_3x3()

    def _face_key_from_direction(direction: Vector) -> str:
        n = (blender_to_game @ direction).normalized()
        abs_x, abs_y, abs_z = abs(n.x), abs(n.y), abs(n.z)
        if abs_x >= abs_y and abs_x >= abs_z:
            return "posx" if n.x >= 0.0 else "negx"
        if abs_y >= abs_x and abs_y >= abs_z:
            return "posy" if n.y >= 0.0 else "negy"
        return "posz" if n.z >= 0.0 else "negz"

    for poly in mesh_data.polygons:
        face_dir = Vector(poly.center)
        if face_dir.length <= 1e-8:
            face_dir = poly.normal.copy()
        face_key = _face_key_from_direction(face_dir)
        idx = canonical_order.index(face_key)

        if layout == "left_to_right":
            u0 = idx / 6.0
            u1 = (idx + 1) / 6.0
            v0, v1 = 0.0, 1.0
        else:
            # Row index is top-to-down in canonical order. Convert to Blender V.
            u0, u1 = 0.0, 1.0
            v0 = 1.0 - ((idx + 1) / 6.0)
            v1 = 1.0 - (idx / 6.0)

        uv_corners = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        rot_steps = uv_rotation_steps_by_face.get(face_key, 0) % 4
        if rot_steps:
            uv_corners = uv_corners[rot_steps:] + uv_corners[:rot_steps]
        for local_i, loop_idx in enumerate(poly.loop_indices):
            uv_layer[loop_idx].uv = uv_corners[local_i % 4]

    mesh_data.update()


def remove_environment_cubemap_helper(source_collection: bpy.types.Collection) -> bool:
    env_collection = get_collection(source_collection, ENV_HELPER_COLLECTION_NAME)
    if env_collection is None:
        return False

    for obj in list(env_collection.objects):
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except Exception:
            pass

    if env_collection.users <= 1:
        try:
            bpy.data.collections.remove(env_collection)
        except Exception:
            pass
    return True


def create_environment_cubemap_helper(
    source_collection: bpy.types.Collection,
    image_path: Optional[str] = None,
    image: Optional[bpy.types.Image] = None,
) -> Optional[bpy.types.Object]:
    if source_collection is None:
        return None

    env_collection = _ensure_environment_helper_collection(source_collection)

    helper_obj = env_collection.objects.get(ENV_HELPER_OBJECT_NAME)
    if helper_obj is None:
        mesh_data = bpy.data.meshes.new(ENV_HELPER_OBJECT_NAME + "_Mesh")
        helper_obj = bpy.data.objects.new(ENV_HELPER_OBJECT_NAME, mesh_data)
        env_collection.objects.link(helper_obj)

        # Unit cube centered at origin; we scale it based on model bounds.
        vertices = [
            (-0.5, -0.5, -0.5),
            (0.5, -0.5, -0.5),
            (0.5, 0.5, -0.5),
            (-0.5, 0.5, -0.5),
            (-0.5, -0.5, 0.5),
            (0.5, -0.5, 0.5),
            (0.5, 0.5, 0.5),
            (-0.5, 0.5, 0.5),
        ]
        faces = [
            # Winding intentionally reversed so normals point inward for cubemap preview.
            (0, 1, 2, 3),
            (4, 7, 6, 5),
            (0, 4, 5, 1),
            (1, 5, 6, 2),
            (2, 6, 7, 3),
            (3, 7, 4, 0),
        ]
        mesh_data.from_pydata(vertices, [], faces)
        mesh_data.update()

    img = image
    if img is None and image_path:
        try:
            img = bpy.data.images.load(image_path, check_existing=True)

            try:
                width, height = int(img.size[0]), int(img.size[1])
                if height == width * 6:
                    logger.log(
                        f"Loaded env cubemap as top->down strip ({width}x{height}). Face order expected: +X, -X, +Y, -Y, +Z, -Z.",
                        "Info",
                        "INFO",
                    )
                elif width == height * 6:
                    logger.log(
                        f"Loaded env cubemap as left->right strip ({width}x{height}). Face order expected: +X, -X, +Y, -Y, +Z, -Z.",
                        "Info",
                        "INFO",
                    )
            except Exception:
                pass
        except Exception as e:
            logger.log(
                f"Failed to load cubemap texture '{image_path}': {e}",
                "Warning",
                "WARNING",
            )

    mat = _get_or_create_environment_material(img)

    if img is not None:
        try:
            _apply_env_preview_uv_layout(helper_obj.data, img)
        except Exception as e:
            logger.log(
                f"Failed to apply env preview UV layout: {e}",
                "Warning",
                "WARNING",
            )

    if not helper_obj.data.materials:
        helper_obj.data.materials.append(mat)
    else:
        helper_obj.data.materials[0] = mat

    min_corner, max_corner = _compute_collection_world_bounds(source_collection)
    if min_corner is not None and max_corner is not None:
        center = (min_corner + max_corner) * 0.5
        extent = max_corner - min_corner
        max_dim = max(extent.x, extent.y, extent.z)
        size = max(4.0, max_dim * 6.0)
        helper_obj.location = center
        helper_obj.scale = (size, size, size)
    else:
        helper_obj.location = (0.0, 0.0, 0.0)
        helper_obj.scale = (40.0, 40.0, 40.0)

    helper_obj.parent = None
    helper_obj.display_type = "TEXTURED"
    return helper_obj


def get_environment_cubemap_image(
    source_collection: bpy.types.Collection,
) -> Optional[bpy.types.Image]:
    if source_collection is None:
        return None

    env_collection = get_collection(source_collection, ENV_HELPER_COLLECTION_NAME)
    if env_collection is None:
        return None

    for obj in env_collection.objects:
        if obj.type != "MESH":
            continue
        mat = obj.active_material
        if mat is None and getattr(obj.data, "materials", None):
            mat = obj.data.materials[0]
        if not mat or not mat.use_nodes or not mat.node_tree:
            continue
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and (
                node.label == ENV_HELPER_IMAGE_NODE_LABEL
                or node.name == ENV_HELPER_IMAGE_NODE_LABEL
            ):
                return getattr(node, "image", None)
    return None


def set_environment_map(
    env_image: bpy.types.Image,
    new_mesh: BattleforgeMesh,
    mesh_index: int,
    model_name: str,
    folder_path: str,
    mip_maps: str = "auto",
) -> bool:
    if not env_image:
        return False

    texture_name = get_converted_texture(
        env_image,
        model_name,
        mesh_index,
        folder_path,
        file_ending=ENV_TEXTURE_SUFFIX,
        dxt_format="DXT5",
        mip_maps=mip_maps,
    )
    if not texture_name:
        return False

    new_mesh.textures.length += 1
    t = Texture()
    t.name = texture_name
    t.length = len(t.name)
    t.identifier = ENV_TEXTURE_IDENTIFIER
    new_mesh.textures.textures.append(t)
    return True


def clean_vector(vec, tol=1e-6):
    """Set any component of vec to 0 if its absolute value is below tol."""
    return Vector([0.0 if abs(c) < tol else c for c in vec])


def collect_ik_atlases_from_blender(
    armature_object, bone_map, *, constraint_name="_LimitRotation", default_purpose_flags=3,
):
    """Preserve imported purpose/chain/damping metadata and artist angle edits."""
    from sr_impex.blender.editors.ik_atlas_editor import collect
    return collect(armature_object, bone_map, default_purpose_flags)


# --- Action export helpers (build/output SKA names) -----------------


def _lookup_export_ska_filename(name: str | None, ska_name_map: dict[str, str]) -> str | None:
    key = _norm_ska_key(name)
    if not key:
        return None
    mapped = ska_name_map.get(key)
    if not mapped:
        return None
    return mapped if mapped.lower().endswith(".ska") else f"{mapped}.ska"


def _apply_ska_name_map_to_animation_set(
    animation_set: AnimationSet | None,
    ska_name_map: dict[str, str],
) -> dict[int, int]:
    crc_map = {}
    if not animation_set or not ska_name_map:
        return crc_map

    for mk in getattr(animation_set, "mode_animation_keys", []) or []:
        for var in getattr(mk, "animation_set_variants", []) or []:
            new_name = _lookup_export_ska_filename(getattr(var, "file", ""), ska_name_map)
            if new_name and new_name != getattr(var, "file", ""):
                old_crc, new_crc = animation_file_crc(var.file), animation_file_crc(new_name)
                if old_crc != new_crc:crc_map[old_crc] = new_crc
                var.file = new_name
                var.length = len(var.file)

    for ms in getattr(animation_set, "animation_marker_sets", []) or []:
        new_name = _lookup_export_ska_filename(getattr(ms, "name", ""), ska_name_map)
        if new_name and new_name != getattr(ms, "name", ""):
            old_crc, new_crc = animation_file_crc(ms.name), animation_file_crc(new_name)
            if old_crc != new_crc:
                crc_map[int(ms.animation_marker_id)] = new_crc
                crc_map[old_crc] = new_crc
                ms.animation_marker_id = new_crc
            ms.name = new_name
            ms.length = len(ms.name)
    return crc_map


def _remap_timing_animation_crcs(animation_timings, crc_map):
    if animation_timings is not None:
        for group in animation_timings.animation_timings:
            for variant in group.timing_variants:
                for event in variant.timings:
                    event.animation_marker_id = crc_map.get(event.animation_marker_id, event.animation_marker_id)


def _apply_ska_name_map_to_effect_set(
    effect_set: EffectSet | None,
    ska_name_map: dict[str, str],
) -> None:
    if not effect_set or not ska_name_map:
        return

    for se in getattr(effect_set, "skel_effekts", []) or []:
        new_name = _lookup_export_ska_filename(getattr(se, "name", ""), ska_name_map)
        if new_name and new_name != getattr(se, "name", ""):
            se.name = new_name
            se.length = len(se.name)


def _find_drs_bsdf(mat: bpy.types.Material):
    if not mat or not mat.use_nodes:
        return None
    for n in mat.node_tree.nodes:
        if n.type == 'BSDF_PRINCIPLED' and n.name == 'DRS Shader':
            return n
    return None


def _find_by_label(mat: bpy.types.Material, node_type: str, *labels: str):
    if not mat or not mat.use_nodes:
        return None
    for n in mat.node_tree.nodes:
        if n.type == node_type and n.label in labels:
            return n
    return None


def _first_image_upstream(socket: bpy.types.NodeSocket, max_depth: int = 16, keyword: str = None):
    """Walk upstream from a socket until we hit a TEX_IMAGE node, else None."""
    seen = set()
    stack = [socket]
    while stack and max_depth > 0:
        max_depth -= 1
        s = stack.pop()
        if not getattr(s, "is_linked", False):
            continue
        src = s.links[0].from_node
        if src in seen:   # avoid cycles
            continue
        seen.add(src)
        if src.type == 'TEX_IMAGE' and getattr(src, "image", None) and (keyword is None or (keyword in src.label)):
            return src.image
        # push all inputs of the upstream node (follow the graph)
        for in_s in getattr(src, "inputs", []):
            if in_s.name == "Factor":
                continue
            if in_s.name == "Vector":
                continue
            stack.append(in_s)
    return None


# endregion

# region Import DRS Model to Blender


def add_skin_weights_to_mesh(
    mesh_object: bpy.types.Object,
    cdsp_mesh_file_data: BattleforgeMesh,
    joint_group: JointGroup,
    armature_object: bpy.types.Object,
) -> None:

    skined_vertices_data = next(
        (
            mesh.vertices
            for mesh in cdsp_mesh_file_data.mesh_data
            if mesh.revision == 12
        ),
    )

    if not skined_vertices_data:
        logger.log(
            f"Mesh {mesh_object.name} does not have skin weights.",
            "Info",
            "INFO",
        )
        return

    names_by_joint = {bone.get(SOURCE_INDEX, index): bone.name
                      for index, bone in enumerate(armature_object.data.bones)}
    for vertex_index, vertex in enumerate(skined_vertices_data):
        for i in range(4):
            if vertex.raw_weights[i] > 0:
                joint_index = vertex.bone_indices[i]
                bone_index = joint_group.joints[joint_index]
                # Blender's hierarchy order can differ from the DRS joint order.
                bone_name = names_by_joint[bone_index]
                if bone_name not in mesh_object.vertex_groups:
                    vertex_group = mesh_object.vertex_groups.new(name=bone_name)
                    vertex_group.add([vertex_index], vertex.raw_weights[i] / 255, "ADD")
                else:
                    vertex_group = mesh_object.vertex_groups[bone_name]
                    vertex_group.add([vertex_index], vertex.raw_weights[i] / 255, "ADD")


def record_bind_pose(bone_list: list[DRSBone], armature: bpy.types.Armature) -> None:
    # Record bind pose transform to parent space
    # Used to set pose bones for animation
    for bone_data in bone_list:
        armature_bone: bpy.types.Bone = armature.bones[bone_data.name]
        matrix_local = armature_bone.matrix_local

        if armature_bone.parent:
            matrix_local = (
                armature_bone.parent.matrix_local.inverted_safe() @ matrix_local
            )
        else:
            matrix_local = super_parent_matrix(armature).inverted_safe() @ matrix_local

        bone_data.bind_loc = matrix_local.to_translation()
        bone_data.bind_rot = matrix_local.to_quaternion()


def create_bone_tree(armature_data: bpy.types.Armature,bone_list: list[DRSBone],bone_data: DRSBone,bone_len: float = 0.1):
    eb = armature_data.edit_bones.new(bone_data.name)
    armature_data.display_type = "STICK"

    m = bone_data.bone_matrix
    r = m.to_3x3()

    # exact head from bind pose
    eb.head = m @ Vector((0, 0, 0))

    # make tail along local +Y of the bind pose, fixed short length
    y_dir = (r @ Vector((0, 1, 0))).normalized()
    if y_dir.length < 1e-8:
        y_dir = Vector((0, 1, 0))  # extremely defensive
    eb.tail = eb.head + y_dir * bone_len

    # roll from bind pose Z axis
    eb.align_roll(r @ Vector((0, 0, 1)))

    # never force connection for coincident heads
    if bone_data.parent != -1:
        parent_name = bone_list[bone_data.parent].name
        parent_bone = armature_data.edit_bones.get(parent_name)
        if parent_bone:
            eb.parent = parent_bone
            eb.use_connect = False  # critical: OFFSET parenting, no merging

    # recurse
    for child in [b for b in bone_list if b.parent == bone_data.identifier]:
        create_bone_tree(armature_data, bone_list, child, bone_len)


def init_bones(skeleton_data: CSkSkeleton, suffix: str = None) -> list[DRSBone]:
    bone_list: list[DRSBone] = []
    skeleton_data.validate()
    display_names = set()

    # Init the Bone List with empty DRSBone Objects
    for i in range(skeleton_data.bone_count):
        bone_list.append(DRSBone())

    # Set the Bone Datapoints
    for i in range(skeleton_data.bone_count):
        bone_data: Bone = skeleton_data.bones[i]

        # Get the RootBone Vertices
        bone_vertices: list[BoneVertex] = skeleton_data.bone_matrices[
            bone_data.identifier
        ].bone_vertices

        vec_0 = Vector(
            (
                bone_vertices[0].position.x,
                bone_vertices[0].position.y,
                bone_vertices[0].position.z,
            )
        )
        vec_1 = Vector(
            (
                bone_vertices[1].position.x,
                bone_vertices[1].position.y,
                bone_vertices[1].position.z,
            )
        )
        vec_2 = Vector(
            (
                bone_vertices[2].position.x,
                bone_vertices[2].position.y,
                bone_vertices[2].position.z,
            )
        )
        vec_3 = Vector(
            (
                bone_vertices[3].position.x,
                bone_vertices[3].position.y,
                bone_vertices[3].position.z,
            )
        )

        # Get the Location of the Bone and flip the Z-Axis
        location = -vec_3
        # # Get the Rotation of the Bone
        rotation = Matrix((vec_0, vec_1, vec_2))
        # # Get the Scale of the Bone
        scale = Vector((1, 1, 1))
        # # Set the Bone Matrix
        location = rotation @ location
        bone_matrix = Matrix.LocRotScale(location, rotation, scale)

        # Set Data
        bone_list_item: DRSBone = bone_list[bone_data.identifier]
        bone_list_item.ska_identifier = bone_data.version
        bone_list_item.identifier = bone_data.identifier
        display_name = display_bone_name(bone_data.name, bone_data.version)
        if display_name in display_names:
            prefix = display_name.encode("utf8")[:48].decode("utf8", errors="ignore")
            display_name = f"{prefix}_{bone_data.version:08x}"
        display_names.add(display_name)
        bone_list_item.name = display_name + (f"_{suffix}" if suffix else "")
        bone_list_item.source_name = bone_data.name
        bone_list_item.extra_words = [bone_vertices[2].parent, bone_vertices[3].parent]
        bone_list_item.parent = bone_vertices[0].parent
        bone_list_item.bone_matrix = bone_matrix

        # Set the Bone Children
        bone_list_item.children = bone_data.children

    # Order the Bones by Parent ID
    bone_list.sort(key=lambda x: x.identifier)

    # Return the BoneList
    return bone_list


def _find_layer_collection(root: bpy.types.LayerCollection, col: bpy.types.Collection):
    if root.collection == col:
        return root
    for ch in root.children:
        flc = _find_layer_collection(ch, col)
        if flc:
            return flc
    return None


def ensure_in_view_layer(col: bpy.types.Collection):
    """Guarantee `col` is present (and not excluded) in the current ViewLayer."""
    scene = bpy.context.scene
    vl = bpy.context.view_layer
    lc = _find_layer_collection(vl.layer_collection, col)
    if lc is None:
        # Not in the scene tree at all → link under scene root
        try:
            scene.collection.children.link(col)
        except RuntimeError:
            pass  # already linked somewhere in the scene
        lc = _find_layer_collection(vl.layer_collection, col)

    # Make sure it isn't excluded/hidden in the ViewLayer
    if lc:
        lc.exclude = False
        lc.hide_viewport = False


def import_csk_skeleton(
    source_collection: bpy.types.Collection, drs_file: DRS, locator_prefix: str = ""
) -> Tuple[bpy.types.Object, list[DRSBone]]:
    # Create the Armature Data
    armature_data: bpy.types.Armature = bpy.data.armatures.new(
        f"{locator_prefix}CSkSkeleton"
    )
    # Create the Armature Object and add the Armature Data to it
    armature_collection = bpy.data.collections.new(
        f"{locator_prefix}Armature_Collection"
    )
    source_collection.children.link(armature_collection)
    # Ensure both collections are visible in the current ViewLayer
    ensure_in_view_layer(source_collection)
    ensure_in_view_layer(armature_collection)

    armature_object: bpy.types.Object = bpy.data.objects.new(
        f"{locator_prefix}Armature", armature_data
    )
    # Now link it to the intended destination collection
    armature_collection.objects.link(armature_object)
    # Create the Skeleton
    bone_list = init_bones(drs_file.csk_skeleton)
    values = tuple(drs_file.csk_skeleton.super_parent.matrix)
    if len(values) == 4:
        values = tuple(value for row in values for value in row)
    armature_data[SUPER_PARENT] = list(values)
    armature_data[SKELETON_VERSION] = drs_file.csk_skeleton.version
    # Directly set armature data to edit mode
    bpy.context.view_layer.objects.active = armature_object

    with ensure_mode("EDIT"):
        # Create the Bone Tree without using bpy.ops or context
        for root_bone in bone_list:
            if root_bone.parent == -1:
                create_bone_tree(armature_data, bone_list, root_bone)
        # Parent the bones using the parent_index from the DRSBone objects
        edit_bones = armature_data.edit_bones

        # Old Approach, working but ugly
        for _, bone_data in enumerate(bone_list):
            if bone_data.parent != -1:  # Root bones have a parent_index of -1
                child_bone = edit_bones.get(bone_data.name)
                # The parent is found by its index in the bone_list
                parent_bone_data = bone_list[bone_data.parent]
                parent_bone = edit_bones.get(parent_bone_data.name)

                if child_bone and parent_bone:
                    child_bone.parent = parent_bone

    for bone_data in bone_list:
        bone = armature_data.bones[bone_data.name]
        bone[SOURCE_NAME] = bone_data.source_name
        bone[SOURCE_KEY] = f"{bone_data.ska_identifier:08x}"
        bone[SOURCE_INDEX] = bone_data.identifier
        if bone_data.children:
            bone[SOURCE_CHILDREN] = list(bone_data.children)
        bone[DISPLAY_NAME] = bone.name
        bone[EXTRA_WORDS] = bone_data.extra_words
        joint = drs_file.csk_skeleton.bone_matrices[bone_data.identifier]
        bone[INV_REF_XYZ] = [value for row in joint.bone_vertices
                             for value in (row.position.x, row.position.y, row.position.z)]
        bone[IMPORTED_REST] = [value for row in bone.matrix_local for value in row]

    record_bind_pose(bone_list, armature_data)

    # auto_align_tails(armature_object)

    return armature_object, bone_list


def create_bone_weights(
    mesh_file: CDspMeshFile, skin_data: CSkSkinInfo, geo_mesh_data: CGeoMesh
) -> list[BoneWeight]:
    total_vertex_count = sum(mesh.vertex_count for mesh in mesh_file.meshes)
    bone_weights = [BoneWeight() for _ in range(total_vertex_count)]
    vertex_positions = [
        vertex.position
        for mesh in mesh_file.meshes
        for vertex in mesh.mesh_data[0].vertices
    ]
    geo_mesh_positions = [
        [vertex.x, vertex.y, vertex.z] for vertex in geo_mesh_data.vertices
    ]

    for index, check in enumerate(vertex_positions):
        j = geo_mesh_positions.index(check)
        bone_weights[index] = BoneWeight(
            skin_data.vertex_data[j].bone_indices, skin_data.vertex_data[j].weights
        )

    return bone_weights


def create_static_mesh(mesh_file: CDspMeshFile, mesh_index: int) -> bpy.types.Mesh:
    battleforge_mesh_data: BattleforgeMesh = mesh_file.meshes[mesh_index]
    # _name = override_name if (override_name != '') else f"State_{i}" if (state == True) else f"{i}"
    mesh_data = bpy.data.meshes.new(f"MeshData_{mesh_index}")

    vertices = list()
    faces = list()
    normals = list()
    uv_list = list()

    for _ in range(battleforge_mesh_data.face_count):
        face = battleforge_mesh_data.faces[_].indices
        faces.append([face[0], face[1], face[2]])

    for _ in range(battleforge_mesh_data.vertex_count):
        vertex = battleforge_mesh_data.mesh_data[0].vertices[_]
        vertices.append(vertex.position)
        normals.append(vertex.normal)
        # Negate the UVs Y Axis before adding them
        uv_list.append((vertex.texture[0], -vertex.texture[1]) if len(vertex.texture) >= 2 else (0.0, 0.0))

    mesh_data.from_pydata(vertices, [], faces)
    if battleforge_mesh_data.mesh_data[0].revision == 0x28001:
        from sr_impex.utilities.vertex_colors import import_color_stream
        import_color_stream(mesh_data,battleforge_mesh_data.mesh_data[0].vertices)
        mesh_data['_sr_color_stream_count']=battleforge_mesh_data.mesh_count
        mesh_data['_sr_color_stream_revisions']=[s.revision for s in battleforge_mesh_data.mesh_data]
    mesh_data.polygons.foreach_set("use_smooth", [True] * len(mesh_data.polygons))
    if bpy.app.version[:2] in [
        (3, 3),
        (3, 4),
        (3, 5),
        (3, 6),
        (4, 0),
    ]:  # pylint: disable=unsubscriptable-object
        mesh_data.use_auto_smooth = True

    custom_normals = [normals[loop.vertex_index] for loop in mesh_data.loops]
    mesh_data.normals_split_custom_set(custom_normals)
    mesh_data.update()

    uv_list = [
        i
        for poly in mesh_data.polygons
        for vidx in poly.vertices
        for i in uv_list[vidx]
    ]
    mesh_data.uv_layers.new().data.foreach_set("uv", uv_list)

    return mesh_data


def import_cdsp_mesh_file(
    mesh_index: int, mesh_file: CDspMeshFile
) -> Tuple[bpy.types.Object, bpy.types.Mesh]:
    # Create the Mesh Data
    mesh_data = create_static_mesh(mesh_file, mesh_index)
    # Create the Mesh Object and add the Mesh Data to it
    mesh_object: bpy.types.Object = bpy.data.objects.new(
        f"CDspMeshFile_{mesh_index}", mesh_data
    )

    return mesh_object, mesh_data


def create_mesh_object(
    drs_file: DRS,
    mesh_index: int,
    dir_name,
    base_name,
    armature_object=None,
):
    # Create the mesh data using your existing helper.
    mesh_data = create_static_mesh(drs_file.cdsp_mesh_file, mesh_index)

    # Create the mesh object.
    mesh_object = bpy.data.objects.new(f"CDspMeshFile_{mesh_index}", mesh_data)

    # Add skin weights if available ==> any of drs_file.cdsp_mesh_file.meshes[mesh_index].mesh_data[n].revision == 12
    if (
        drs_file.csk_skin_info
        and any(
            mesh.revision == 12
            for mesh in drs_file.cdsp_mesh_file.meshes[mesh_index].mesh_data
        )
        and armature_object
    ):
        add_skin_weights_to_mesh(
            mesh_object,
            drs_file.cdsp_mesh_file.meshes[mesh_index],
            drs_file.cdsp_joint_map.joint_groups[mesh_index],
            armature_object,
        )

    # Link armature if a skeleton exists.
    if drs_file.csk_skeleton and armature_object:
        modifier = mesh_object.modifiers.new(type="ARMATURE", name="Armature")
        modifier.object = armature_object

    # Create and assign material.
    material = create_material(
        dir_name, mesh_index, drs_file.cdsp_mesh_file.meshes[mesh_index], base_name, mesh_object
    )
    mesh_data.materials.append(material)

    return mesh_object, mesh_data


def _material_control_states(mesh_object):
    flow = getattr(mesh_object, 'drs_flow', None)
    wind = getattr(mesh_object, 'drs_wind', None)
    flow_state = None if flow is None else {
        'use_flow': bool(flow.use_flow),
        'max_flow_speed': list(flow.max_flow_speed),
        'min_flow_speed': list(flow.min_flow_speed),
        'flow_speed_change': list(flow.flow_speed_change),
        'flow_scale': list(flow.flow_scale),
    }
    wind_state = None if wind is None else {
        'wind_response': float(wind.wind_response),
        'wind_height': float(wind.wind_height),
    }
    material = getattr(mesh_object, 'active_material', None)
    color_node = _find_by_label(material, 'RGB', 'Refraction Color')
    image_node = _find_by_label(material, 'TEX_IMAGE', 'Refraction Map (_ref)')
    image = getattr(image_node, 'image', None) if image_node else None
    flags = getattr(mesh_object, 'drs_material', None)
    refraction_state = {
        'color': list(color_node.outputs[0].default_value) if color_node and color_node.outputs else None,
        'image_name': image.name if image else None,
        'image_path': image.filepath if image else None,
        'use_ref_map': bool(getattr(flags, 'use_ref_map', False)) if flags else False,
        'use_env_map': bool(getattr(flags, 'use_env_map', False)) if flags else False,
        'bit_18': bool(int(getattr(flags, 'bool_parameter', 0)) & (1 << 18)) if flags else False,
    }
    return flow_state, wind_state, refraction_state


def setup_material_parameters(mesh_object: bpy.types.Object, drs_file: DRS, mesh_index: int):
    # after you've created `mesh_object` for mesh index `mesh_index`…
    # Seed Material flags + Flow custom props on the object so users can edit them.
    mesh_object["_drs_material_importing"] = True
    try:
        bf_mesh = drs_file.cdsp_mesh_file.meshes[mesh_index]
        # bool_parameter
        if hasattr(mesh_object, "drs_material") and mesh_object.drs_material:
            # FADED001..004 force AlphaTest while reading, independent of bit 0.
            # Our modern FADED006 export must store that effective state.
            legacy_alpha=bf_mesh.material_parameters in (-86061055,-86061054,-86061053,-86061052)
            mesh_object.drs_material.bool_parameter = int(bf_mesh.bool_parameter)|(1 if legacy_alpha else 0)
            mesh_object["_drs_imported_bool_parameter"] = int(bf_mesh.bool_parameter)
            _update_alpha_connection(mesh_object)
            _update_parameter_connection(mesh_object)
            _update_refraction_connection(mesh_object)
            _update_flu_apply_mask_state(mesh_object)
            _initialize_ref_env_toggles_from_import(mesh_object)
        # flow
        if hasattr(mesh_object, "drs_flow") and mesh_object.drs_flow:
            fl = bf_mesh.flow
            # Flow is a generic vector list; only the Default handler uses these
            # four IDs as flow controls. Older blocks do not contain this list.
            use = (bf_mesh.material_id & 0xffff) == 0x6466 and bf_mesh.material_parameters == -86061050 and any(
                identifier in (1668707377,1668707378,1668707379,1668707380)
                for identifier, _ in fl.entries)
            mesh_object.drs_flow.use_flow = use
            if use:
                mesh_object.drs_flow.max_flow_speed = (
                    fl.max_flow_speed.x,
                    fl.max_flow_speed.y,
                    fl.max_flow_speed.z,
                    fl.max_flow_speed.w,
                )
                mesh_object.drs_flow.min_flow_speed = (
                    fl.min_flow_speed.x,
                    fl.min_flow_speed.y,
                    fl.min_flow_speed.z,
                    fl.min_flow_speed.w,
                )
                mesh_object.drs_flow.flow_speed_change = (
                    fl.flow_speed_change.x,
                    fl.flow_speed_change.y,
                    fl.flow_speed_change.z,
                    fl.flow_speed_change.w,
                )
                mesh_object.drs_flow.flow_scale = (
                    fl.flow_scale.x,
                    fl.flow_scale.y,
                    fl.flow_scale.z,
                    fl.flow_scale.w,
                )

            _update_flow_nodes(mesh_object.drs_flow)
        # wind
        if (bf_mesh.material_id & 0xffff) == 0x6466 and hasattr(mesh_object, "drs_wind") and mesh_object.drs_wind:
            # get data from materials list
            wind_response = 0.0
            wind_height = 0.0
            for mat in bf_mesh.materials.materials:
                if mat.identifier == 1668510776: # wind_response
                    wind_response = mat.wind_response
                if mat.identifier == 1668510777: # wind_height
                    wind_height = mat.wind_height
            mesh_object.drs_wind.wind_response = wind_response
            mesh_object.drs_wind.wind_height = wind_height
            # Update geometry nodes with imported values
            _update_wind_nodes(mesh_object.drs_wind)
    except Exception:
        # Keep import robust if legacy property groups are unavailable.
        pass
    finally:
        from sr_impex.blender.editors.material_editor import modern, hydrate_object_flow
        if modern(mesh_object.active_material):
            hydrate_object_flow(mesh_object, drs_file.cdsp_mesh_file.meshes[mesh_index])
        if "_drs_material_importing" in mesh_object:
            del mesh_object["_drs_material_importing"]
    from sr_impex.blender.editors.material_editor import modern, sync_object
    if modern(mesh_object.active_material):
        sync_object(mesh_object)


def setup_armature(source_collection, drs_file: DRS, locator_prefix: str = ""):
    armature_object, bone_list = None, None
    if drs_file.csk_skeleton is not None:
        armature_object, bone_list = import_csk_skeleton(
            source_collection, drs_file, locator_prefix
        )
        # Optionally: add any shared animation setup here.
    return armature_object, bone_list


def create_material(
    dir_name: str, mesh_index: int, mesh_data: BattleforgeMesh, base_name: str, mesh_object: bpy.types.Object = None
) -> bpy.types.Material:
    modules = []

    for texture in mesh_data.textures.textures:
        if texture.length > 0:
            match texture.identifier:
                case 1684432499:
                    modules.append("_col")
                case 1936745324:
                    modules.append("_par")
                case 1852992883:
                    modules.append("_nor")
                case 1919116143:
                    modules.append("_ref")

    drs_material: "DRSMaterial" = DRSMaterial(
        f"MaterialData_{base_name}_{mesh_index}", modules=modules
    )

    # Set Alpha Test based on bool_parameter bit 0
    use_alpha_test = mesh_data.bool_parameter & (1 << 0)
    # Set Decal Mode based on bool_parameter bit 1.
    use_decal_mode = mesh_data.bool_parameter & (1 << 1)

    for texture in mesh_data.textures.textures:
        if texture.length > 0:
            match texture.identifier:
                case 1684432499:
                    drs_material.set_color_map(texture.name, dir_name, use_alpha_test, use_decal_mode)
                case 1936745324:
                    drs_material.set_parameter_map(texture.name, dir_name)
                case 1852992883:
                    drs_material.set_normal_map(texture.name, dir_name)
                case 1919116143:
                    drs_material.set_refraction_map(
                        texture.name, dir_name, mesh_data.refraction.rgb
                    )
                case 1668510770:
                    drs_material.set_flumap(texture.name, dir_name)

    if mesh_object and (mesh_data.material_id & 0xffff) == 0x6466:
        drs_material.create_wind_nodes(mesh_object)

    from sr_impex.blender.editors.material_editor import import_settings
    import_settings(drs_material.material, mesh_data, dir_name)
    return drs_material.material


def create_collision_shape_box_object(
    box_shape: BoxShape, index: int
) -> bpy.types.Object:
    # Extract the lower-left and upper-right corner coordinates
    llc = box_shape.geo_aabox.lower_left_corner  # Vector3
    urc = box_shape.geo_aabox.upper_right_corner  # Vector3

    # Ensure the coordinates are in the correct order
    x0, x1 = sorted((llc.x, urc.x))
    y0, y1 = sorted((llc.y, urc.y))
    z0, z1 = sorted((llc.z, urc.z))

    # Define the vertices of the box in local space
    vertices = [
        (x0, y0, z0),
        (x1, y0, z0),
        (x1, y1, z0),
        (x0, y1, z0),
        (x0, y0, z1),
        (x1, y0, z1),
        (x1, y1, z1),
        (x0, y1, z1),
    ]

    # Define the faces of the box (each face is a list of four vertex indices)
    faces = [
        (0, 1, 2, 3),  # Bottom face
        (4, 5, 6, 7),  # Top face
        (0, 1, 5, 4),  # Front face
        (1, 2, 6, 5),  # Right face
        (2, 3, 7, 6),  # Back face
        (3, 0, 4, 7),  # Left face
    ]

    # Create a new mesh and object for the box
    box_shape_mesh_data = bpy.data.meshes.new("CollisionBoxMesh")
    box_object = bpy.data.objects.new(f"CollisionBox_{index}", box_shape_mesh_data)

    # Create the mesh from the vertices and faces
    box_shape_mesh_data.from_pydata(vertices, [], faces)
    box_shape_mesh_data.update()

    transform_matrix = get_base_transform(box_shape.coord_system)

    # Assign the transformation matrix to the object's world matrix
    box_object.matrix_world = transform_matrix

    # Display the object as wired
    box_object.display_type = "WIRE"
    box_object.hide_render = True

    return box_object


def create_collision_shape_sphere_object(
    sphere_shape: SphereShape, index: int
) -> bpy.types.Object:
    sphere_shape_mesh_data = bpy.data.meshes.new("CollisionSphereMesh")
    sphere_object = bpy.data.objects.new(
        f"CollisionSphere_{index}", sphere_shape_mesh_data
    )

    with new_bmesh() as bm:
        segments = 32
        radius = sphere_shape.geo_sphere.radius
        transform_matrix = get_base_transform(sphere_shape.coord_system)

        # Create the sphere using bmesh
        create_uvsphere(
            bm,
            u_segments=segments,
            v_segments=segments,
            radius=radius,
            matrix=transform_matrix,
            calc_uvs=False,
        )

        # Finish up, write the bmesh into the mesh
        bm.to_mesh(sphere_shape_mesh_data)

    # Display the object as wired
    sphere_object.display_type = "WIRE"
    sphere_object.hide_render = True

    return sphere_object


def create_collision_shape_cylinder_object(
    cylinder_shape: CylinderShape, index: int
) -> bpy.types.Object:
    cylinder_shape_mesh_data = bpy.data.meshes.new("CollisionCylinderMesh")
    cylinder_object = bpy.data.objects.new(
        f"CollisionCylinder_{index}", cylinder_shape_mesh_data
    )

    with new_bmesh() as bm:
        segments = 32
        radius = cylinder_shape.geo_cylinder.radius
        depth = cylinder_shape.geo_cylinder.height
        base_transform = get_base_transform(cylinder_shape.coord_system)
        base_translation = base_transform.to_translation()
        # We need to rotate the cylinder by 90 degrees cause the cylinder is always created along the z axis, but we need it along the y axis for imported models
        additional_rot = Matrix.Rotation(radians(90), 4, "X")
        new_rotation = additional_rot @ base_transform
        transform_matrix = new_rotation.to_4x4()
        transform_matrix.translation = base_translation.copy()
        # Add half the height to the translation to center the cylinder
        transform_matrix.translation.y += depth / 2

        # Create the cylinder using bmesh
        create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=segments,
            radius1=radius,  # Diameter at the bottom
            radius2=radius,  # Diameter at the top (same for cylinder)
            depth=depth,
            matrix=transform_matrix,
            calc_uvs=False,
        )

        # Finish up, write the bmesh into the mesh
        bm.to_mesh(cylinder_shape_mesh_data)

    # Display the object as wired
    cylinder_object.display_type = "WIRE"
    cylinder_object.hide_render = True

    return cylinder_object


def import_collision_shapes(
    source_collection: bpy.types.Collection, drs_file: DRS
) -> None:
    # Create a Collision Shape Collection to store the Collision Shape Objects
    collision_shape_collection: bpy.types.Collection = bpy.data.collections.new(
        "CollisionShapes_Collection"
    )
    source_collection.children.link(collision_shape_collection)
    # Create a Box Collection to store the Box Objects
    box_collection: bpy.types.Collection = bpy.data.collections.new("Boxes_Collection")
    collision_shape_collection.children.link(box_collection)
    for _ in range(drs_file.collision_shape.box_count):
        box_object = create_collision_shape_box_object(
            drs_file.collision_shape.boxes[_], _
        )
        box_collection.objects.link(box_object)

    # Create a Sphere Collection to store the Sphere Objects
    sphere_collection: bpy.types.Collection = bpy.data.collections.new(
        "Spheres_Collection"
    )
    collision_shape_collection.children.link(sphere_collection)
    for _ in range(drs_file.collision_shape.sphere_count):
        sphere_object = create_collision_shape_sphere_object(
            drs_file.collision_shape.spheres[_], _
        )
        sphere_collection.objects.link(sphere_object)

    # Create a Cylinder Collection to store the Cylinder Objects
    cylinder_collection: bpy.types.Collection = bpy.data.collections.new(
        "Cylinders_Collection"
    )
    collision_shape_collection.children.link(cylinder_collection)
    for _ in range(drs_file.collision_shape.cylinder_count):
        cylinder_object = create_collision_shape_cylinder_object(
            drs_file.collision_shape.cylinders[_], _
        )
        cylinder_collection.objects.link(cylinder_object)


def import_animation_ik_atlas(
    armature_object, animation_set, bone_list, *, create_limits=True,
):
    from sr_impex.blender.editors.ik_atlas_editor import import_atlas
    import_atlas(armature_object, animation_set, bone_list, create_limits)


def import_cgeo_mesh(cgeo_mesh: CGeoMesh, collection: bpy.types.Collection) -> None:
    start_time = time.time()
    cgeo_mesh_mesh = bpy.data.meshes.new("CGeoMesh")
    vertices = list()
    faces = list()

    for face in cgeo_mesh.faces:
        faces.append([face.indices[0], face.indices[1], face.indices[2]])

    for vertex in cgeo_mesh.vertices:
        vertices.append([vertex.x, vertex.y, vertex.z])

    cgeo_mesh_mesh.from_pydata(vertices, [], faces)
    cgeo_mesh_mesh.polygons.foreach_set(
        "use_smooth", [True] * len(cgeo_mesh_mesh.polygons)
    )
    if bpy.app.version[:2] in [
        (3, 3),
        (3, 4),
        (3, 5),
        (3, 6),
        (4, 0),
    ]:  # pylint: disable=unsubscriptable-object
        cgeo_mesh_mesh.use_auto_smooth = True

    cgeo_mesh_object = bpy.data.objects.new("CGeoMesh", cgeo_mesh_mesh)
    cgeo_mesh_object.display_type = "WIRE"
    collection.objects.link(cgeo_mesh_object)
    end_time = time.time()
    logger.log(f"Imported CGeoMesh in {end_time - start_time:.2f} seconds.")


def import_obb_tree(
    obb_tree: CGeoOBBTree,
    collection: bpy.types.Collection,
    limit_depth: int,
    view_depth: int | None = None,
) -> None:
    """
    Creates a true hierarchical representation of the OBB tree in Blender
    using nested collections and efficient object creation.
    """
    if not obb_tree.obb_nodes:
        print("OBBTree has no nodes to import.")
        return

    start_time = time.time()

    # --- Create a single, reusable cube mesh ---
    # This avoids using the slow bpy.ops operator in a loop.
    template_mesh = bpy.data.meshes.new("OBB_Cube_Mesh")
    template_mesh.from_pydata(
        [
            (-1, -1, -1),
            (1, -1, -1),
            (1, 1, -1),
            (-1, 1, -1),
            (-1, -1, 1),
            (1, -1, 1),
            (1, 1, 1),
            (-1, 1, 1),
        ],
        [],
        [
            (0, 1, 2, 3),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ],
    )
    template_mesh.update()

    blender_collections = [None] * len(obb_tree.obb_nodes)

    # --- Create a cache for materials to avoid creating duplicate ones ---
    material_cache = {}

    def create_node_hierarchy(node_index, parent_collection):
        if blender_collections[node_index] is not None:
            return blender_collections[node_index]

        node_data: OBBNode = obb_tree.obb_nodes[node_index]

        if node_data.node_depth > limit_depth:
            return None

        # --- Create a new collection for this node ---
        node_collection = bpy.data.collections.new(
            f"OBB_Node_{node_index}_Depth_{node_data.node_depth}"
        )
        parent_collection.children.link(node_collection)
        blender_collections[node_index] = node_collection

        # --- Create the Visual Object using the template mesh (very fast) ---
        cube_obj = bpy.data.objects.new(f"OBB_Node_{node_index}", template_mesh)
        node_collection.objects.link(cube_obj)

        # Set the transformation from the OBB data
        transform_matrix = get_base_transform_transposed(
            node_data.oriented_bounding_box
        )
        cube_obj.matrix_world = transform_matrix
        if view_depth is not None and node_data.node_depth != view_depth:
            cube_obj.hide_viewport = True
            cube_obj.hide_render = True

        # --- Use a cached material for visualization ---
        mat = material_cache.get(node_data.node_depth)
        if not mat:
            mat = bpy.data.materials.new(name=f"OBB_Depth_{node_data.node_depth}_Mat")
            mat.use_nodes = True
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf:
                gradient = (
                    1.0 - node_data.node_depth / 11.0
                )  # Normalized over an assumed max depth
                bsdf.inputs["Base Color"].default_value = (
                    gradient,
                    gradient,
                    gradient,
                    1,
                )
                mat.blend_method = "BLEND"
                bsdf.inputs["Alpha"].default_value = 0.25
            material_cache[node_data.node_depth] = mat

        cube_obj.data.materials.append(mat)

        # --- Recursive Creation for Children ---
        if node_data.first_child_index > 0:
            create_node_hierarchy(node_data.first_child_index, node_collection)

        if node_data.second_child_index > 0:
            create_node_hierarchy(node_data.second_child_index, node_collection)

        return node_collection

    # Create a root collection for the entire OBB Tree
    obb_tree_root_collection = bpy.data.collections.new("OBBTree_Hierarchy")
    collection.children.link(obb_tree_root_collection)

    # Start the recursive creation from the root node (index 0)
    create_node_hierarchy(0, obb_tree_root_collection)

    end_time = time.time()
    logger.log(f"OBB Tree creation took {end_time - start_time:.2f} seconds.")


def import_bounding_box(
    cdsp_mesh_file: CDspMeshFile, collection: bpy.types.Collection
) -> None:
    """
    Creates a wireframe cube in Blender that represents the Axis-Aligned Bounding Box (AABB)
    defined by the lower-left and upper-right corners.

    Args:
        cdsp_mesh_file (CDspMeshFile): The data object containing the bounding box corners.
        collection (bpy.types.Collection): The collection to link the new object to.
    """
    start_time = time.time()
    # Extract the corner vectors from the input data
    llc_data = cdsp_mesh_file.bounding_box_lower_left_corner
    urc_data = cdsp_mesh_file.bounding_box_upper_right_corner

    # Convert to Blender's Vector type for easier math
    llc = Vector((llc_data.x, llc_data.y, llc_data.z))
    urc = Vector((urc_data.x, urc_data.y, urc_data.z))

    # 1. Calculate the dimensions (size) of the bounding box
    dimensions = urc - llc

    # 2. Calculate the center of the bounding box
    # This will be the location of the cube's origin in Blender
    center = llc + (dimensions / 2.0)

    # 3. Create the cube primitive at the calculated center
    bpy.ops.mesh.primitive_cube_add(
        size=1, enter_editmode=False, align="WORLD", location=center
    )
    bbox_obj = bpy.context.object
    bbox_obj.name = "AABB_BoundingBox"

    # 4. Set the final dimensions of the cube
    bbox_obj.dimensions = dimensions

    # 5. Link the new object to your target collection and unlink from the scene's default
    # This prevents the object from appearing in the wrong place in the outliner
    scene_collection = bpy.context.scene.collection
    if scene_collection.name in [c.name for c in bbox_obj.users_collection]:
        scene_collection.objects.unlink(bbox_obj)

    if collection.name not in [c.name for c in bbox_obj.users_collection]:
        collection.objects.link(bbox_obj)

    # 6. Set display properties for better visualization
    bbox_obj.display_type = "WIRE"  # Show as a wireframe
    bbox_obj.show_in_front = True  # Make the wireframe visible through other objects

    end_time = time.time()
    logger.log(f"AABB Bounding Box creation took {end_time - start_time:.2f} seconds.")


def load_drs(
    context: bpy.types.Context,
    filepath="",
    apply_transform=True,
    import_collision_shape=False,
    import_animation=True,
    import_all_supported_animations=False,
    smooth_animation=True,
    import_ik_atlas=False,
    use_control_rig=False,
    import_modules=True,
    import_geomesh=False,
    import_obbtree=False,
    limit_obb_depth=5,
    import_bb=False,
    import_environment_cubemap=True,
):
    start_time = time.time()
    base_name = os.path.basename(filepath).split(".")[0]
    dir_name = os.path.dirname(filepath)
    from sr_impex.blender.asset_resolution import library as model_library
    model_library(context,filepath).refresh()
    drs_file: DRS = DRS().read(filepath)
    if hasattr(drs_file,'unsupported_effect_set_version'):
        logger.log(f'Legacy EffectSet v{drs_file.unsupported_effect_set_version} is retained without preview. Saving a new EffectSet replaces it.',
                   'Legacy EffectSet','WARNING')

    from sr_impex.blender.effect_preview import stop_other_audio
    stop_other_audio(context.scene)
    source_collection: bpy.types.Collection = bpy.data.collections.new(
        "DRSModel_" + base_name
    )
    context.scene.collection.children.link(source_collection)

    persist_locator_blob_on_collection(source_collection, drs_file)
    from sr_impex.utilities.building_export import persist_resource
    persist_resource(source_collection,filepath,drs_file)
    source_collection['_sr_format']='DRS'
    if hasattr(drs_file,'unsupported_effect_set_version'):
        source_collection['_sr_legacy_effectset_version']=drs_file.unsupported_effect_set_version
    source_collection['_sr_node_inventory']=json.dumps([n.name for n in drs_file.nodes[1:]])
    if drs_file.collision_shape is not None:
        from sr_impex.utilities.resource_container import payload_bytes
        source_collection['_sr_preserved_collision']=payload_bytes(drs_file.collision_shape).hex()
    persist_animset_blob_on_collection(source_collection, drs_file)
    persist_effect_blob_on_collection(source_collection, drs_file)
    if drs_file.drw_resource_meta is not None:
        meta = drs_file.drw_resource_meta
        meta_blob = {
            "version": meta.version, "resource_class": meta.resource_class, "identifier": meta.hash,
        }
        if meta._opaque_raw is not None:
            meta_blob["raw_hex"] = meta._opaque_raw.hex()
        if meta._trailing_bytes:
            meta_blob["trailing_hex"] = meta._trailing_bytes.hex()
        source_collection[RESOURCE_META] = json.dumps(meta_blob)

    armature_object, bone_list = setup_armature(source_collection, drs_file)

    mesh_collection: bpy.types.Collection = bpy.data.collections.new(
        "Meshes_Collection"
    )
    source_collection.children.link(mesh_collection)
    imported_mesh_objects: List[bpy.types.Object] = []

    for mesh_index in range(drs_file.cdsp_mesh_file.mesh_count):
        mesh_object, _ = create_mesh_object(
            drs_file, mesh_index, dir_name, base_name, armature_object
        )
        setup_material_parameters(mesh_object, drs_file, mesh_index)
        try:
            flow_state, wind_state, refraction_state = _material_control_states(mesh_object)
            mesh_object[METADATA_KEY] = capture_metadata(
                drs_file.cdsp_mesh_file.meshes[mesh_index], flow_state, wind_state, refraction_state
            )
        except (ValueError, TypeError, OSError) as exc:
            logger.log(f"Could not preserve imported material data for {mesh_object.name}: {exc}", "Warning", "WARNING")
        mesh_collection.objects.link(mesh_object)
        imported_mesh_objects.append(mesh_object)

    if drs_file.collision_shape is not None and import_collision_shape:
        import_collision_shapes(source_collection, drs_file)

    if (
        drs_file.animation_set is not None
        and armature_object is not None
        and import_animation
    ):
        referenced_animation_files: set[str] = set()
        with ensure_mode("POSE"):
            for animation_key in drs_file.animation_set.mode_animation_keys:
                for variant in animation_key.animation_set_variants:
                    variant_dir = os.path.dirname(variant.file)
                    if variant_dir in ("", "."):
                        referenced_animation_files.add(variant.file.lower())
                    # Ensure file exists
                    if not os.path.exists(import_file(dir_name, variant.file,required=False)):
                        logger.log(
                            f"Animation file {variant.file} not found in {dir_name}.",
                            "Warning",
                            "WARNING",
                        )
                        continue
                    ska_file: SKA = SKA().read(import_file(dir_name, variant.file))
                    # Create the Animation
                    import_ska_animation(
                        ska_file,
                        armature_object,
                        bone_list,
                        variant.file,
                        smooth_animation,
                        filepath,
                        map_collection=source_collection,
                    )

            if import_all_supported_animations:
                additional_loaded: list[str] = []
                try:
                    ska_candidates = [
                        file_name
                        for file_name in os.listdir(dir_name)
                        if file_name.lower().endswith(".ska")
                    ]
                except OSError as exc:
                    logger.log(
                        f"Failed to read animation folder {dir_name}: {exc}",
                        "Warning",
                        "WARNING",
                    )
                    ska_candidates = []

                for file_name in sorted(ska_candidates, key=str.lower):
                    if file_name.lower() in referenced_animation_files:
                        continue

                    full_path = os.path.join(dir_name, file_name)
                    if not os.path.isfile(full_path):
                        continue

                    try:
                        ska_file = SKA().read(full_path)
                        import_ska_animation(
                            ska_file,
                            armature_object,
                            bone_list,
                            file_name,
                            smooth_animation,
                            filepath,
                            map_collection=source_collection,
                        )
                        additional_loaded.append(file_name)
                    except Exception as exc:
                        logger.log(
                            f"Failed to import additional animation {file_name}: {exc}",
                            "Warning",
                            "WARNING",
                        )

                if additional_loaded:
                    logger.log(
                        "Additionally loaded animations: "
                        + ", ".join(additional_loaded),
                        "Animation Import",
                        "INFO",
                    )

    if (
        drs_file.csk_skeleton is not None
        and armature_object is not None
        and drs_file.animation_set is not None
        and bone_list is not None
    ):
        import_animation_ik_atlas(armature_object, drs_file.animation_set, bone_list,
                                  create_limits=import_ik_atlas)

    if import_modules and drs_file.cdrw_locator_list is not None:
        slocator_collection = bpy.data.collections.new("SLocators_Collection")
        for slocator in drs_file.cdrw_locator_list.slocators:
            process_slocator_import(
                slocator,
                slocator_collection,
                bone_list,
                armature_object,
                dir_name,
                smooth_animation,
            )
        source_collection.children.link(slocator_collection)

    if import_obbtree and drs_file.cgeo_obb_tree is not None:
        debug_collection = find_or_create_collection(
            source_collection, "Debug_Collection"
        )
        import_obb_tree(drs_file.cgeo_obb_tree, debug_collection, limit_obb_depth)

    if import_geomesh and drs_file.cgeo_mesh is not None:
        debug_collection = find_or_create_collection(
            source_collection, "Debug_Collection"
        )
        import_cgeo_mesh(drs_file.cgeo_mesh, debug_collection)

    if import_bb and drs_file.cdsp_mesh_file is not None:
        debug_collection = find_or_create_collection(
            source_collection, "Debug_Collection"
        )
        import_bounding_box(drs_file.cdsp_mesh_file, debug_collection)

    # Apply the Transformations to the Source Collection
    parent_under_game_axes(source_collection, apply_transform)

    if import_environment_cubemap:
        try:
            env_texture_name = find_environment_texture_name_in_drs(drs_file)
            if env_texture_name:
                env_texture_path = _resolve_env_texture_path(dir_name, env_texture_name)
                if os.path.exists(env_texture_path):
                    create_environment_cubemap_helper(
                        source_collection,
                        image_path=env_texture_path,
                    )
                else:
                    logger.log(
                        f"Environment cubemap not found on disk: {env_texture_path}",
                        "Warning",
                        "WARNING",
                    )
        except Exception as e:  # pylint: disable=broad-except
            logger.log(
                f"Failed to import environment cubemap helper: {e}",
                "Warning",
                "WARNING",
            )

    for mesh_object in imported_mesh_objects:
        try:
            _initialize_ref_env_toggles_from_import(mesh_object, context)
        except Exception:
            pass

    # Visual rig enhancements
    if armature_object:
        if use_control_rig:
            # Build a re-oriented "node & wire" control rig; the deform rig
            # is hidden and driven via world-space COPY_TRANSFORMS.
            armature_collection = None
            for child in source_collection.children:
                if "Armature" in child.name:
                    armature_collection = child
                    break
            build_control_rig(
                deform_armature=armature_object,
                bone_list=bone_list,
                parent_collection=armature_collection or source_collection,
            )
        else:
            # Apply Maya-style joint spheres to the deform rig itself
            apply_joint_display(armature_object)


    from sr_impex.blender.external_resources import remember_imported
    remember_imported(source_collection)
    # Print the Time Measurement
    logger.log(
        f"Imported {base_name} in {time.time() - start_time:.2f} seconds.",
        "Import Time",
        "INFO",
    )
    logger.display()
    return {"FINISHED"}


# endregion

# region Export Blender Model to DRS


def create_unified_mesh(meshes_collection: bpy.types.Collection) -> bpy.types.Mesh:
    """Create a unified Mesh from a Collection of Meshes."""

    with new_bmesh() as bm_out:
        for obj in meshes_collection.objects:
            if obj.type != "MESH":
                continue

            # Build a temporary BMesh from the object's raw mesh in object-local space.
            bm_tmp = bmesh.new()
            bm_tmp.from_mesh(obj.data)
            # Intentionally do not apply obj.matrix_world here.

            # Pipe into the output BMesh
            tmp_me = bpy.data.meshes.new(name="__tmp__")
            bm_tmp.to_mesh(tmp_me)
            bm_tmp.free()

            bm_out.from_mesh(tmp_me)
            bpy.data.meshes.remove(tmp_me)

        # Weld tiny duplicates after the transform
        bm_out.verts.ensure_lookup_table()
        remove_doubles(bm_out, verts=bm_out.verts, dist=1e-6)

        # Bake to a new Mesh
        unified = bpy.data.meshes.new("unified_mesh")
        bm_out.to_mesh(unified)

    return unified


def create_cgeo_mesh(unique_mesh: bpy.types.Mesh) -> CGeoMesh:
    """Create a CGeoMesh from a Blender Mesh Object."""
    _cgeo_mesh = CGeoMesh()
    _cgeo_mesh.index_count = len(unique_mesh.polygons) * 3
    _cgeo_mesh.vertex_count = len(unique_mesh.vertices)
    _cgeo_mesh.faces = []
    _cgeo_mesh.vertices = []

    for _face in unique_mesh.polygons:
        new_face = Face()
        new_face.indices = [_face.vertices[0], _face.vertices[1], _face.vertices[2]]
        _cgeo_mesh.faces.append(new_face)

    for _vertex in unique_mesh.vertices:
        _cgeo_mesh.vertices.append(
            Vector4(_vertex.co.x, _vertex.co.y, _vertex.co.z, 1.0)
        )

    return _cgeo_mesh


def create_cgeo_obb_tree(unified_mesh: bpy.types.Mesh) -> CGeoOBBTree:
    unified_mesh.calc_loop_triangles()
    vcount = len(unified_mesh.vertices)
    verts = np.empty(vcount * 3, dtype=np.float64)
    unified_mesh.vertices.foreach_get("co", verts)
    verts = verts.reshape(vcount, 3)
    tris = np.array(
        [lt.vertices[:] for lt in unified_mesh.loop_triangles], dtype=np.int32
    )
    tri_count = len(tris)
    if tri_count == 0:
        tree = CGeoOBBTree()
        tree.matrix_count = 0
        tree.obb_nodes = []
        tree.triangle_count = 0
        tree.faces = []
        return tree

    tri_centroids = verts[tris].mean(axis=1)

    def volume_from_axes(points: np.ndarray, aaaaa: np.ndarray):
        pp = points @ aaaaa
        mn = pp.min(axis=0)
        mx = pp.max(axis=0)
        e = 0.5 * (mx - mn)
        return float(8.0 * e[0] * e[1] * e[2])

    def pca_axes(points: np.ndarray):
        c = points.mean(axis=0)
        xx = points - c
        _uu, _ss, vt = np.linalg.svd(xx, full_matrices=len(points)<3)
        aa = vt.T
        if np.linalg.det(aa) < 0:
            aa[:, 2] *= -1.0
        return aa

    def rodrigues(w):
        t = np.linalg.norm(w)
        if t < 1e-12:
            return np.eye(3)
        k = w / t
        kk = np.array(
            [[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]], dtype=np.float64
        )
        return np.eye(3) + np.sin(t) * kk + (1 - np.cos(t)) * (kk @ kk)

    def nm_simplex(func, x0, step, iters):
        x = np.array(
            [
                x0,
                x0 + np.array([step, 0, 0]),
                x0 + np.array([0, step, 0]),
                x0 + np.array([0, 0, step]),
            ],
            dtype=np.float64,
        )
        fx = np.array([func(xi) for xi in x], dtype=np.float64)
        for _ in range(iters):
            order = np.argsort(fx)
            x = x[order]
            fx = fx[order]
            c = x[:3].mean(axis=0)
            xr = c + (c - x[3])
            fr = func(xr)
            if fr < fx[0]:
                xe = c + 2 * (xr - c)
                fe = func(xe)
                x[3], fx[3] = (xe, fe) if fe < fr else (xr, fr)
            elif fr < fx[2]:
                x[3], fx[3] = xr, fr
            else:
                xc = c + 0.5 * (x[3] - c)
                fc = func(xc)
                if fc < fx[3]:
                    x[3], fx[3] = xc, fc
                else:
                    x[1:] = x[0] + 0.5 * (x[1:] - x[0])
                    fx[1:] = np.array([func(xi) for xi in x[1:]])
        order = np.argsort(fx)
        return x[order][0], fx[order][0]

    def hybbrid_orientation(points: np.ndarray):
        # Seeds: PCA, identity, plus up to two hull feature frames.
        bm = bmesh.new()
        for p in points:
            bm.verts.new((float(p[0]), float(p[1]), float(p[2])))
        bm.verts.ensure_lookup_table()
        bmesh.ops.convex_hull(bm, input=bm.verts[:])
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        hh = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
        normals = [
            np.array(f.normal[:], dtype=np.float64)
            for f in bm.faces
            if f.normal.length > 1e-12
        ]
        edges = []
        for e in bm.edges:
            d = hh[e.verts[1].index] - hh[e.verts[0].index]
            n = np.linalg.norm(d)
            if n > 1e-9:
                edges.append(d / n)
        bm.free()

        seeds = [pca_axes(points), np.eye(3)]
        if normals:
            z = normals[0] / (np.linalg.norm(normals[0]) + 1e-30)
            if edges:
                t = edges[0]
                u = t - z * (t @ z)
                if np.linalg.norm(u) > 1e-9:
                    u /= np.linalg.norm(u)
                    v = np.cross(z, u)
                    seeds.append(np.column_stack([u, v, z]))
        if len(normals) > 1:
            z = normals[-1] / (np.linalg.norm(normals[-1]) + 1e-30)
            if edges:
                t = edges[-1]
                u = t - z * (t @ z)
                if np.linalg.norm(u) > 1e-9:
                    u /= np.linalg.norm(u)
                    v = np.cross(z, u)
                    seeds.append(np.column_stack([u, v, z]))

        best_a = seeds[0]
        best_v = volume_from_axes(points, best_a)
        step = 0.15  # ~8.6°
        iters = 10

        for a0 in seeds:
            def func(w):
                rrr = rodrigues(w)
                aaa = a0 @ rrr
                if np.linalg.det(aaa) < 0:
                    aaa[:, 2] = np.cross(aaa[:, 0], aaa[:, 1])
                return volume_from_axes(points, aaa)

            w_best, v_best = nm_simplex(func, np.zeros(3), step, iters)
            if v_best < best_v:
                rrr = rodrigues(w_best)
                best_a = a0 @ rrr
                if np.linalg.det(best_a) < 0:
                    best_a[:, 2] = np.cross(best_a[:, 0], best_a[:, 1])
                best_v = v_best

        ppp = points @ best_a
        mn = ppp.min(axis=0)
        mx = ppp.max(axis=0)
        e = 0.5 * (mx - mn)
        mid = 0.5 * (mx + mn)
        c = mid @ best_a.T
        return c, best_a, np.maximum(e + 1e-6, 1e-9)

    def build(face_idx: np.ndarray, depth: int, nodes: list) -> int:
        uniq = np.unique(tris[face_idx].reshape(-1))
        pts = verts[uniq]
        c, aaaa, eeee = hybbrid_orientation(pts)

        cs = CMatCoordinateSystem()
        cs.position = Vector3(x=float(c[0]), y=float(c[1]), z=float(c[2]))
        scaled = aaaa * eeee[None, :]
        m_store = scaled.T  # store rows; importer does one transpose
        cs.matrix = Matrix3x3(
            matrix=[
                float(m_store[0, 0]),
                float(m_store[0, 1]),
                float(m_store[0, 2]),
                float(m_store[1, 0]),
                float(m_store[1, 1]),
                float(m_store[1, 2]),
                float(m_store[2, 0]),
                float(m_store[2, 1]),
                float(m_store[2, 2]),
            ]
        )

        node = OBBNode()
        node.oriented_bounding_box = cs
        node.first_child_index = 0
        node.second_child_index = 0
        node.skip_pointer = 0
        node.node_depth = depth
        node.triangle_offset = len(face_order)
        node.total_triangles = int(len(face_idx))

        my = len(nodes)
        nodes.append(node)

        if len(face_idx) <= MIN_TRIS or depth >= MAX_DEPTH:
            face_order.extend(face_idx.tolist())
            return my

        axis_id = int(np.argmax(eeee))
        dir_world = aaaa[:, axis_id] / (np.linalg.norm(aaaa[:, axis_id]) + 1e-30)
        vals = (tri_centroids[face_idx] - c) @ dir_world
        med = np.median(vals)
        left_mask = vals <= med
        right_mask = ~left_mask
        left_idx = face_idx[left_mask]
        right_idx = face_idx[right_mask]
        if len(left_idx) == 0 or len(right_idx) == 0:
            order = np.argsort(vals)
            half = len(order) // 2
            if half == 0:
                face_order.extend(face_idx.tolist())
                return my
            left_idx = face_idx[order[:half]]
            right_idx = face_idx[order[half:]]

        li = build(left_idx, depth + 1, nodes)
        ri = build(right_idx, depth + 1, nodes)
        nodes[my].first_child_index = li if li > 0 else 0
        nodes[my].second_child_index = ri if ri > 0 else 0
        return my

    nodes: list[OBBNode] = []
    face_order=[]
    all_faces = np.arange(tri_count, dtype=np.int32)
    build(all_faces, 0, nodes)
    if len(nodes)>65535:raise ValueError('OBB tree exceeds the 16-bit node index limit')
    def wire(index,skip):
        node=nodes[index];node.skip_pointer=skip
        if node.first_child_index:
            wire(node.first_child_index,node.second_child_index)
            wire(node.second_child_index,skip)
    wire(0,0)

    tree = CGeoOBBTree()
    tree.matrix_count = len(nodes)
    tree.obb_nodes = nodes
    tree.triangle_count = tri_count
    out_faces = []
    for a, b, c in tris[face_order]:
        _face = Face()
        _face.indices = [int(a), int(b), int(c)]
        out_faces.append(_face)
    tree.faces = out_faces
    return tree


def create_cdsp_joint_map(
    add_skin_mesh: bool,
    mesh_bone_data: List[Dict[str, int]],
    bone_map: Dict[str, Dict[str, int]],
) -> CDspJointMap:
    """Create a CDspJointMap. If empty is True, the CDspJointMap will be empty."""
    _joint_map = CDspJointMap()

    if add_skin_mesh:
        for _mesh_index, per_mesh_bone_data in enumerate(mesh_bone_data):
            _joint_map.joint_group_count += 1
            _joint_group = JointGroup()
            _joint_group.joint_count = len(per_mesh_bone_data) - 1  # -1 for root_ref
            _joint_group.joints = [-1] * _joint_group.joint_count
            root_added = False
            for bone_name, local_index in per_mesh_bone_data.items():
                if bone_name != "root_ref":
                    bone_identifier = bone_map[bone_name]["id"]
                    _joint_group.joints[local_index] = bone_identifier
                    if bone_identifier == 0:
                        root_added = True
                        # Update the root_ref in the mesh_bone_data
                        mesh_bone_data[_mesh_index]["root_ref"] = local_index
            _joint_map.joint_groups.append(_joint_group)
            # Assure, that we have added the root in any case
            if not root_added:
                # Add the root to the end of the list
                _joint_group.joints.extend([0])
                _joint_group.joint_count += 1
                # Add a note to the mesh_bone_data
                mesh_bone_data[_mesh_index]["root_ref"] = _joint_group.joint_count - 1
    else:
        _joint_map.joint_group_count = 0
        _joint_map.joint_groups = []
    return _joint_map


def set_color_map(sock_or_node, new_mesh, mesh_index, model_name, folder_path, mip_maps: str = "auto") -> bool:
    # resolve image
    img = None
    if hasattr(sock_or_node, "links"):         # socket
        img = _first_image_upstream(sock_or_node, 16, "_col")
    elif getattr(sock_or_node, "type", "") == 'TEX_IMAGE':
        img = getattr(sock_or_node, "image", None)
    if not img:
        logger.log("Color map not found on the DRS Shader input chain.", "Error", "ERROR")
        return False
    new_mesh.textures.length += 1
    t = Texture()
    t.name = get_converted_texture(img, model_name, mesh_index, folder_path, file_ending="_col", dxt_format="DXT5", extra_args=["-bc","u"], mip_maps=mip_maps)
    t.length = len(t.name)
    t.identifier = 1684432499
    new_mesh.textures.textures.append(t)
    return True


def set_normal_map(sock_or_node, new_mesh, mesh_index, model_name, folder_path, mip_maps: str = "auto"):
    img = None
    if hasattr(sock_or_node, "links"):
        img = _first_image_upstream(sock_or_node, 16, "_nor")
    elif getattr(sock_or_node, "type", "") == 'TEX_IMAGE':
        img = getattr(sock_or_node, "image", None)
    if not img:
        return
    new_mesh.textures.length += 1
    t = Texture()
    t.name = get_converted_texture(img, model_name, mesh_index, folder_path, file_ending="_nor", dxt_format="DXT1", extra_args=["-at","0.0", "-bc","u"], mip_maps=mip_maps)
    t.length = len(t.name)
    t.identifier = 1852992883
    new_mesh.textures.textures.append(t)


def set_metallic_roughness_emission_map(
    metallic_src, roughness_src, emission_src, flu_mask_src,   # NEW: flu_mask_src
    new_mesh, mesh_index, model_name, folder_path, mip_maps: str = "auto"):
    # resolve images from sockets/nodes
    img_r = _first_image_upstream(metallic_src, 16, "_par")  if hasattr(metallic_src, "links")  else (metallic_src.image  if metallic_src else None)
    img_g = _first_image_upstream(roughness_src, 16, "_par") if hasattr(roughness_src, "links") else (roughness_src.image if roughness_src else None)
    img_b = _first_image_upstream(flu_mask_src, 16, "_par")  if hasattr(flu_mask_src, "links")  else (flu_mask_src.image  if flu_mask_src else None)
    img_a = _first_image_upstream(emission_src, 16, "_par")  if hasattr(emission_src, "links")  else (emission_src.image  if emission_src else None)

    imgs = [img_r, img_g, img_b, img_a]
    provided = [i for i in imgs if i]

    # If nothing is present, bail
    if not provided:
        logger.log("No Metallic/Roughness/Emission/Flu Mask maps found on the DRS Shader input chain.", "Warning", "WARNING")
        return

    # Two allowed patterns:
    # 1) Single-image packing: all non-None entries point to the same Image instance -> copy channels from that image
    # 2) Multi-image packing: every non-None entry is a distinct Image instance (artist provided separate images per semantic) -> pull channels separately
    # Any other combination (e.g. some duplicates but not all equal) is considered a mixed case and is rejected.
    unique_ids = {id(i) for i in provided}
    if len(unique_ids) not in (1, len(provided)):
        # Mixed case detected
        logger.log(
            "Inconsistent parameter map sources: some channels reference the same image while others reference different images.\n"
            f"Found sources -> R: {getattr(img_r,'name',None)}, G: {getattr(img_g,'name',None)}, B: {getattr(img_b,'name',None)}, A: {getattr(img_a,'name',None)}\n"
            "Accepted patterns: either a single image providing all channels OR separate image per channel. Mixed usage is unsupported — please use one of the two patterns.",
            "Error",
            "ERROR",
        )
        return

    # pick size from first available image and validate sizes for multi-image case
    base_img = provided[0]
    try:
        width, height = base_img.size
    except Exception:
        logger.log(f"Unable to read size from image '{getattr(base_img,'name',str(base_img))}'.", "Error", "ERROR")
        return

    if len(unique_ids) > 1:
        # ensure all images have identical dimensions
        for im in provided[1:]:
            if getattr(im, 'size', (None, None)) != (width, height):
                logger.log(
                    "Parameter map source size mismatch: all source images must have identical width/height.\n"
                    f"Sizes -> base ({base_img.name}): {width}x{height}, {im.name}: {getattr(im,'size',(None,None))}",
                    "Error",
                    "ERROR",
                )
                return

    # helper to read raw pixels and channel count
    def read_pixels(img):
        # ensure image has pixel data loaded
        try:
            px = list(img.pixels[:])
        except Exception:
            # try to load/reload image then read again
            try:
                img.reload()
                px = list(img.pixels[:])
            except Exception:
                logger.log(f"Failed to read pixel data from image '{getattr(img,'name',str(img))}'.", "Error", "ERROR")
                return None, None
        channels = getattr(img, 'channels', 4)
        return px, channels

    px_r, ch_r = (None, 0)
    px_g, ch_g = (None, 0)
    px_b, ch_b = (None, 0)
    px_a, ch_a = (None, 0)
    if img_r:
        px_r, ch_r = read_pixels(img_r)
        if px_r is None:
            return
    if img_g:
        px_g, ch_g = read_pixels(img_g)
        if px_g is None:
            return
    if img_b:
        px_b, ch_b = read_pixels(img_b)
        if px_b is None:
            return
    if img_a:
        px_a, ch_a = read_pixels(img_a)
        if px_a is None:
            return

    # accessor for arbitrary channel counts
    def get_chan(px, channels, pix_idx, chan_idx):
        if px is None:
            return 0.0
        if channels == 4:
            return px[4 * pix_idx + chan_idx]
        if channels == 3:
            if chan_idx < 3:
                return px[3 * pix_idx + chan_idx]
            return 1.0
        if channels == 2:
            # assume [R, A] or [G, A] style — map R->R, else provide 0/1 defaults
            if chan_idx == 0:
                return px[2 * pix_idx]
            if chan_idx == 3:
                return px[2 * pix_idx + 1]
            return 0.0
        if channels == 1:
            return px[pix_idx]
        # unknown channel count
        return 0.0

    # create new image and fill pixels
    new_img = bpy.data.images.new(name="temp_param_map", width=width, height=height, alpha=True, float_buffer=False)
    new_pixels = [0.0] * (width * height * 4)
    for pix in range(width * height):
        # R = Metallic -> take channel 0 from img_r if present
        r = get_chan(px_r, ch_r, pix, 0) if img_r else 0.0
        # G = Roughness -> take channel 1 from img_g if present
        g = get_chan(px_g, ch_g, pix, 1) if img_g else 0.0
        # B = Flu Mask -> take channel 2 from img_b if present
        b = get_chan(px_b, ch_b, pix, 2) if img_b else 0.0
        # A = Emission -> take channel 3 from img_a if present
        a = get_chan(px_a, ch_a, pix, 3) if img_a else 0.0
        base = 4 * pix
        new_pixels[base + 0] = r
        new_pixels[base + 1] = g
        new_pixels[base + 2] = b
        new_pixels[base + 3] = a

    new_img.pixels[:] = new_pixels
    new_img.file_format = "PNG"
    new_img.alpha_mode = "CHANNEL_PACKED"
    new_img.update()

    new_mesh.textures.length += 1
    t = Texture()
    t.name = get_converted_texture(new_img, model_name, mesh_index, folder_path, file_ending="_par", dxt_format="DXT5", extra_args=["-bc","u", "-sepalpha"], mip_maps=mip_maps)
    t.length = len(t.name)
    t.identifier = 1936745324
    new_mesh.textures.textures.append(t)


def set_flu_map_from_material(mat: bpy.types.Material,
                              new_mesh,
                              mesh_index: int,
                              model_name: str,
                              folder_path: str,
                              mip_maps: str = "auto") -> bool:
    """
    Export the Flu tile map (_flu) if present in the material.
    Looks for 'Flu Map Layer 1' or 'Flu Map Layer 2' image nodes created by DRSMaterial.
    """
    if not mat or not mat.use_nodes:
        return False

    nt = mat.node_tree
    flu_img = None

    # Find either Flu L1 or L2; both point to the same image in DRSMaterial
    for n in nt.nodes:
        if n.type == 'TEX_IMAGE' and (n.label in {'Flu Map Layer 1', 'Flu Map Layer 2'}):
            flu_img = n.image
            if flu_img:
                break

    if not flu_img:
        return False

    # Write texture record
    new_mesh.textures.length += 1
    t = Texture()
    t.name = get_converted_texture(
        flu_img,
        model_name,
        mesh_index,
        folder_path,
        file_ending="_flu",
        dxt_format="DXT5",
        mip_maps=mip_maps
    )
    t.length = len(t.name)
    t.identifier = 1668510770  # Flu identifier used by importer to call set_flumap(...)
    new_mesh.textures.textures.append(t)
    return True


def set_refraction_color_and_map(refraction_color_node, refraction_map_node, new_mesh, mesh_index, model_name, folder_path, mip_maps: str = "auto") -> List[float]:
    # default color
    rgb = [0.0, 0.0, 0.0]
    # get color
    if hasattr(refraction_color_node, "outputs") and len(refraction_color_node.outputs) > 0:
        color = refraction_color_node.outputs[0].default_value
        rgb = [color[0], color[1], color[2]]
    else:
        logger.log("Refraction color node has no outputs. Using default color [0.0, 0.0, 0.0].", "Warning", "WARNING")

    # get image from refraction map node (TEX_IMAGE)
    img = None
    if hasattr(refraction_map_node, "image"):
        img = refraction_map_node.image
    if not img:
        logger.log("Refraction map image not found on the DRS Shader input chain. Just using default color and no Map.", "Warning", "WARNING")
        return rgb

    new_mesh.textures.length += 1
    t = Texture()
    t.name = get_converted_texture(img, model_name, mesh_index, folder_path, file_ending="_ref", dxt_format="DXT5", extra_args=["-bc","u"], mip_maps=mip_maps)
    t.length = len(t.name)
    t.identifier = 1919116143
    new_mesh.textures.textures.append(t)
    return rgb


def create_mesh(
    mesh: bpy.types.Object,
    mesh_index: int,
    model_name: str,
    folder_path: str,
    flip_normals: bool,
    add_skin_mesh: bool = False,
    mip_maps: str = "auto",
    env_cubemap_image: Optional[bpy.types.Image] = None,
) -> Tuple[Union[BattleforgeMesh, None], Dict[str, int]]:
    """Create a Battleforge Mesh from a Blender Mesh Object."""
    if flip_normals:
        with ensure_mode("EDIT"):
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.flip_normals()
            bpy.ops.mesh.select_all(action="DESELECT")

    mesh.data.calc_tangents()
    per_mesh_bone_data: Dict[str, int] = {}
    per_mesh_bone_data["root_ref"] = -1

    new_mesh = BattleforgeMesh()
    new_mesh.vertex_count = len(mesh.data.vertices)
    new_mesh.face_count = len(mesh.data.polygons)
    new_mesh.faces = []

    from sr_impex.utilities.vertex_colors import COLOR_ATTRIBUTE,COLOR_STREAM_KEY,color_stream_bytes
    use_color_stream=bool(mesh.data.get(COLOR_STREAM_KEY,False))
    color_attribute=mesh.data.color_attributes.get(COLOR_ATTRIBUTE) if use_color_stream else None
    if use_color_stream and (not color_attribute or color_attribute.domain!='POINT'):
        raise ValueError(f"{mesh.name}: SR Color0 must be a point-domain color attribute")
    color_revisions=list(mesh.data.get('_sr_color_stream_revisions',[0x28001])) if use_color_stream else []
    if use_color_stream and (not color_revisions or color_revisions[0]!=0x28001 or
                            len(set(color_revisions))!=len(color_revisions) or
                            any(r not in (0x28001,12288,2049,131073,12) for r in color_revisions)):
        raise ValueError(f"{mesh.name}: unsupported vertex-color stream layout")
    if use_color_stream:
        from sr_impex.blender.editors.material_editor import modern
        material=mesh.active_material
        if not modern(material) or material.drs_settings.material_type not in ('Textured','SimpleTextured'):
            raise ValueError(f"{mesh.name}: 0x28001 export currently requires Textured or SimpleTextured material")
    if use_color_stream:
        color_revisions=[r for r in color_revisions if r!=12]
        if add_skin_mesh:color_revisions.append(12)
    new_mesh.mesh_count = len(color_revisions) if use_color_stream else (2 if not add_skin_mesh else 3)
    new_mesh.mesh_data = []

    _mesh_0_data = MeshData()
    _mesh_0_data.vertices = [Vertex() for _ in range(new_mesh.vertex_count)]
    _mesh_0_data.revision = 163841 if use_color_stream else 133121
    _mesh_0_data.vertex_size = 24 if use_color_stream else 32

    _mesh_1_data = MeshData()
    _mesh_1_data.vertices = [Vertex() for _ in range(new_mesh.vertex_count)]
    _mesh_1_data.revision = 12288
    _mesh_1_data.vertex_size = 24

    if add_skin_mesh:
        _mesh_2_data = MeshData()
        _mesh_2_data.vertices = [Vertex() for _ in range(new_mesh.vertex_count)]
        _mesh_2_data.revision = 12
        _mesh_2_data.vertex_size = 8

    for _face in mesh.data.polygons:
        new_face = Face()
        new_face.indices = []
        for index in _face.loop_indices:
            vertex: bpy.types.MeshLoop = mesh.data.loops[index]
            vertex2: bpy.types.MeshVertex = mesh.data.vertices[vertex.vertex_index]
            position = vertex2.co
            normal = vertex.normal
            uv = mesh.data.uv_layers.active.data[index].uv.copy()
            uv.y = -uv.y
            _mesh_0_data.vertices[vertex.vertex_index] = Vertex(
                position=position, normal=normal, texture=uv,
                diffuse=color_stream_bytes(color_attribute,vertex.vertex_index) if use_color_stream else [0,0,0,0]
            )

            if new_mesh.mesh_count > 1:
                tangent = vertex.tangent
                bitangent = vertex.bitangent_sign * normal.cross(tangent)
                # Switch X and Y as the Tangent is flipped
                tangent = Vector((tangent.y, tangent.x, tangent.z))
                _mesh_1_data.vertices[vertex.vertex_index] = Vertex(
                    tangent=tangent, bitangent=bitangent
                )

            if add_skin_mesh:
                weights = []
                bone_indices = []
                weight_sum = 0.0
                influence_count = 0
                for group in vertex2.groups:
                    # only if weight > 0.0
                    if group.weight <= 0.0:
                        continue
                    # Weight is between 0.0 and 1.0, we need to convert it to 0-255
                    weight = int(group.weight * 255)
                    weight_sum += group.weight
                    influence_count += 1
                    bone_name = mesh.vertex_groups[group.group].name
                    # Compact local indices (0..N-1) so unused vertex groups cannot
                    # leave -1 gaps or overflow JointGroup.joints.
                    local_index = per_mesh_bone_data.get(bone_name)
                    if local_index is None:
                        local_index = len(per_mesh_bone_data) - 1  # excludes "root_ref"
                        per_mesh_bone_data[bone_name] = local_index
                    weights.append(weight)
                    bone_indices.append(local_index)

                while len(weights) < 4:
                    weights.append(0)
                    bone_indices.append(-1)  # Root Reference, we update that later.

                # Check if we have more than 4 weights, if so, we need to clip them
                if len(weights) > 4:
                    logger.log(
                        f"More than 4 weights found for vertex {vertex.vertex_index}. Clipping to 4.",
                        "Warning",
                        "WARNING",
                    )
                    # We remove the lowest weights until we have 4 left
                    while len(weights) > 4:
                        min_weight_index = weights.index(min(weights))
                        weights.pop(min_weight_index)
                        bone_indices.pop(min_weight_index)

                # Keep a normalized float skin normalized after conversion to
                # UNORM8. Assign only the rounding remainder to the strongest
                # influence; unweighted or non-normalized inputs are not guessed.
                if influence_count <= 4 and abs(weight_sum-1.0)<1e-5 and sum(weights):
                    strongest=max(range(4),key=lambda i:weights[i])
                    weights[strongest]+=255-sum(weights)

                _mesh_2_data.vertices[vertex.vertex_index] = Vertex(
                    raw_weights=weights, bone_indices=bone_indices
                )

            new_face.indices.append(vertex.vertex_index)

        new_mesh.faces.append(new_face)

    new_mesh.mesh_data.append(_mesh_0_data)
    if not use_color_stream:new_mesh.mesh_data.append(_mesh_1_data)
    else:
        for revision in color_revisions[1:]:
            if revision==12:continue
            if revision==12288:new_mesh.mesh_data.append(_mesh_1_data)
            else:
                stream=MeshData();stream.revision=revision
                stream.vertex_size=24 if revision==2049 else 20 if revision==131073 else 24
                stream.vertices=[Vertex(position=v.position,normal=v.normal,texture=v.texture,diffuse=v.diffuse)
                                 for v in _mesh_0_data.vertices]
                new_mesh.mesh_data.append(stream)
    if add_skin_mesh:
        new_mesh.mesh_data.append(_mesh_2_data)

    # We need to investigate the Bounding Box further, as it seems to be wrong
    (
        new_mesh.bounding_box_lower_left_corner,
        new_mesh.bounding_box_upper_right_corner,
    ) = get_bb(mesh)
    from sr_impex.blender.editors.material_editor import modern, export_material
    if modern(mesh.active_material):
        export_material(mesh, new_mesh, mesh_index, model_name, folder_path, mip_maps, get_converted_texture)
        return new_mesh, per_mesh_bone_data
    new_mesh.material_id = 25702

    # Gather user flags
    user_flags = 0
    use_env_map = False
    use_ref_map = False
    try:
        mp = getattr(mesh, "drs_material", None)
        if mp:
            user_flags = int(mp.bool_parameter)
            use_env_map = bool(getattr(mp, "use_env_map", False))
            use_ref_map = bool(getattr(mp, "use_ref_map", ((user_flags >> 18) & 1) != 0))
    except Exception:
        user_flags = 0
        use_env_map = False
        use_ref_map = False

    mat = mesh.active_material if hasattr(mesh, "active_material") else None
    bsdf = _find_drs_bsdf(mat)  # Principled named "DRS Shader" (created in material builder) :contentReference[oaicite:1]{index=1}
    group = None
    if mat and mat.use_nodes:
        for n in mat.node_tree.nodes:
            if n.type == 'GROUP' and (n.label == 'AIO DRS Engine' or n.name == 'DRS_Engine_Group'):
                group = n
                break

    # BSDF inputs we care about (these are stable names)
    base_color_in = bsdf.inputs.get("Base Color")   if bsdf else None
    normal_in     = bsdf.inputs.get("Normal")       if bsdf else None

    # Flu map images live in labeled nodes created by the material builder
    flu_tex_l1 = _find_by_label(mat, 'TEX_IMAGE', 'Flu Map Layer 1', 'Flu Map Layer 2')  # either one suffices :contentReference[oaicite:2]{index=2}

    # For Flu Mask (B) prefer the engine output (semantic source). It’s a VALUE output, not an image,
    # so for packing we fall back to the artist override image if present, otherwise we’ll use 0.
    flu_mask_src = None
    if group and "Flu Mask" in group.outputs:
        flu_mask_src = group.outputs["Flu Mask"]  # tells us Flu Mask exists in the graph
    if flu_mask_src is None:
        logger.log(f"Flu Mask output not found in DRS Engine group for mesh {mesh.name}.", "Info", "INFO")
    # Provide an image when available (artist override)
    flu_mask_img_node = _find_by_label(mat, 'TEX_IMAGE', 'Separate Flu Mask')

    # Artist override maps (images) — used to assemble _par
    metal_img_node     = _find_by_label(mat, 'TEX_IMAGE', 'Separate Metallic')
    rough_img_node     = _find_by_label(mat, 'TEX_IMAGE', 'Separate Roughness')
    emis_img_node      = _find_by_label(mat, 'TEX_IMAGE', 'Separate Emission')
    param_img_node     = _find_by_label(mat, 'TEX_IMAGE', 'Parameter Map (_par)')  # optional fallback
    color_img_node     = _find_by_label(mat, 'TEX_IMAGE', 'Color Map (_col)')
    normal_img_node    = _find_by_label(mat, 'TEX_IMAGE', 'Normal Map (_nor)')
    ref_img_node       = _find_by_label(mat, 'TEX_IMAGE', 'Refraction Map (_ref)')
    ref_col_node       = _find_by_label(mat, 'RGB', 'Refraction Color')

    # Assure we have .image not None
    if metal_img_node and not getattr(metal_img_node, "image", None):
        metal_img_node = None
    if rough_img_node and not getattr(rough_img_node, "image", None):
        rough_img_node = None
    if emis_img_node and not getattr(emis_img_node, "image", None):
        emis_img_node = None
    if param_img_node and not getattr(param_img_node, "image", None):
        param_img_node = None
    if color_img_node and not getattr(color_img_node, "image", None):
        color_img_node = None
    if normal_img_node and not getattr(normal_img_node, "image", None):
        normal_img_node = None
    if ref_img_node and not getattr(ref_img_node, "image", None):
        ref_img_node = None

    use_refraction_map = use_ref_map
    has_refraction_map = ref_img_node is not None
    has_env_cubemap = env_cubemap_image is not None
    effective_bit_18 = (use_refraction_map and has_refraction_map) or (use_env_map and has_env_cubemap)

    if use_refraction_map and has_refraction_map and not use_env_map:
        logger.log(
            f"Mesh {mesh.name}: exporting the refraction map also sets bit 18, "
            "which the Default engine material registers as UseEnvironmentMap. "
            "Review the resulting material in the editor.",
            "Warning", "WARNING",
        )

    if use_refraction_map and not has_refraction_map:
        logger.log(
            f"Use Refraction Map is enabled for mesh {mesh.name}, but no refraction map image is available. Bit 18 will not be set from the refraction path.",
            "Warning",
            "WARNING",
        )

    if use_env_map and not has_env_cubemap:
        logger.log(
            f"Use Env Map is enabled for mesh {mesh.name}, but no environment cubemap is available. Bit 18 will not be set from the env path.",
            "Warning",
            "WARNING",
        )

    effective_flags = user_flags
    if effective_bit_18:
        effective_flags |= (1 << 18)
    else:
        effective_flags &= ~(1 << 18)

    def _bit(i: int) -> bool:
        return ((effective_flags >> i) & 1) != 0

    # -86061055: Bool, Textures, Refraction, Materials
    # -86061054: Bool, Textures, Refraction, Materials, LOD
    # -86061053: Bool, Textures, Refraction, Materials, LOD, Empty String
    # -86061052: Bool, Textures, Refraction, Materials, LOD, Empty String, Material Stuff
    # -86061051: Bool, Textures, Refraction, Materials, LOD, Empty String, Material Stuff
    # -86061050: Bool, Textures, Refraction, Materials, LOD, Empty String, Material Stuff, Flow

    new_mesh.material_parameters = -86061050  # Hex: 0xFADED006
    new_mesh.material_stuff = -1  # Native CDspMaterialCore constructor default.
    # Level of Detail
    new_mesh.level_of_detail = LevelOfDetail()  # Added for Hex 0xFADED002 onwards
    # Empty String
    new_mesh.empty_string = EmptyString()  # Added for Hex 0xFADED003 onwards
    # Flow
    new_mesh.flow = Flow() # Added for Hex 0xFADED006 onwards

    # Individual Material Parameters depending on the MaterialID:
    new_mesh.bool_parameter = effective_flags
    # Textures
    new_mesh.textures = Textures()

    # --- COLOR / ALPHA from BSDF chain ---
    # Color map is required → resolve from BSDF.Base Color chain (falls back to the labeled image)
    color_src = base_color_in if (base_color_in and base_color_in.is_linked) else color_img_node
    if not set_color_map(color_src, new_mesh, mesh_index, model_name, folder_path, mip_maps):
        print(f"Failed to set color map for mesh {mesh.name}. Aborting mesh export.")
        return None, per_mesh_bone_data

    env_texture_written = False
    if use_env_map and env_cubemap_image is not None:
        env_texture_written = set_environment_map(
            env_cubemap_image,
            new_mesh,
            mesh_index,
            model_name,
            folder_path,
            mip_maps,
        )
        if not env_texture_written:
            logger.log(
                f"Use Env Map is enabled for mesh {mesh.name}, but exporting the environment cubemap failed. _env texture was not written.",
                "Warning",
                "WARNING",
            )

    # Keep bool bit 18 aligned with what could actually be exported.
    if use_env_map and has_env_cubemap and not env_texture_written and not (use_refraction_map and has_refraction_map):
        new_mesh.bool_parameter &= ~(1 << 18)

    # --- NORMAL from BSDF chain (bit 17) ---
    if _bit(17):
        normal_src = normal_in if (normal_in and normal_in.is_linked) else normal_img_node
        if normal_src is None:
            logger.log(f"Normal map is enabled in bit 17, but no normal map found for mesh {mesh.name}.", "Warning", "WARNING")
        set_normal_map(
            normal_src, new_mesh, mesh_index, model_name, folder_path, mip_maps
        )

    # --- PARAM (_par) from artist images (bit 16) ---
    if _bit(16):
        # Metallic / Roughness / Emission image sources
        mr_src_r = metal_img_node or (param_img_node.outputs['Color'] if param_img_node else None)
        mr_src_g = rough_img_node or (param_img_node.outputs['Color'] if param_img_node else None)
        mr_src_a = emis_img_node  or (param_img_node.outputs['Alpha'] if param_img_node else None)
        mr_src_b = flu_mask_src or (flu_mask_img_node if flu_mask_img_node else None)

        set_metallic_roughness_emission_map(
            mr_src_r, mr_src_g, mr_src_a, mr_src_b,
            new_mesh, mesh_index, model_name, folder_path, mip_maps
        )

        # --- FLU map image (behind bit 16, same enable as the par system) ---
        if flu_tex_l1 and getattr(flu_tex_l1, "image", None):
            new_mesh.textures.length += 1
            t = Texture()
            t.name = get_converted_texture(flu_tex_l1.image, model_name, mesh_index, folder_path, file_ending="_flu", dxt_format="DXT5", mip_maps=mip_maps)
            t.length = len(t.name)
            t.identifier = 1668510770
            new_mesh.textures.textures.append(t)

    # --- SR override Flow from UI (only when enabled)
    try:
        fp = getattr(mesh, "drs_flow", None)
        if fp and not bool(fp.use_flow):
            new_mesh.flow.length = 0
        elif fp and bool(fp.use_flow):
            new_mesh.flow.length = 4
            # push vectors
            v = new_mesh.flow
            # each is Vector4(x,y,z,w)
            (
                v.max_flow_speed.x,
                v.max_flow_speed.y,
                v.max_flow_speed.z,
                v.max_flow_speed.w,
            ) = fp.max_flow_speed
            (
                v.min_flow_speed.x,
                v.min_flow_speed.y,
                v.min_flow_speed.z,
                v.min_flow_speed.w,
            ) = fp.min_flow_speed
            (
                v.flow_speed_change.x,
                v.flow_speed_change.y,
                v.flow_speed_change.z,
                v.flow_speed_change.w,
            ) = fp.flow_speed_change
            v.flow_scale.x, v.flow_scale.y, v.flow_scale.z, v.flow_scale.w = (
                fp.flow_scale
            )
            # material_parameters path that includes Flow is -86061050 in your writer
            # (that branch writes 'flow' and the extra material blocks)
            new_mesh.material_parameters = -86061050
    except Exception:
        logger.log(
            f"An error occurred while setting the Flow override for mesh {mesh.name}.",
            "Warning",
            "WARNING",
        )

    # Refraction
    refraction = Refraction()
    refraction.length = 1
    if _bit(18):
        refraction_src = ref_img_node if ref_img_node else None
        refraction_color = ref_col_node if ref_col_node else None
        refraction.rgb = set_refraction_color_and_map(
            refraction_color, refraction_src, new_mesh, mesh_index, model_name, folder_path, mip_maps
        )
    else:
        refraction.rgb = [0.0, 0.0, 0.0]
    new_mesh.refraction = refraction

    # Materials
    # Defaults are used for new meshes; imported values are restored below.
    new_mesh.materials = Materials()

    # --- SR override Wind from UI
    try:
        wp = getattr(mesh, "drs_wind", None)
        if wp:
            # Iterate through the default materials to find and set wind values
            for mat in new_mesh.materials.materials:
                if mat.identifier == 1668510776: # wind_response ID
                    mat.wind_response = float(wp.wind_response)
                elif mat.identifier == 1668510777: # wind_height ID
                    mat.wind_height = float(wp.wind_height)
    except Exception:
        logger.log(
            f"An error occurred while setting the Wind override for mesh {mesh.name}.",
            "Warning",
            "WARNING",
        )

    if METADATA_KEY in mesh:
        try:
            flow_state, wind_state, refraction_state = _material_control_states(mesh)
            missing = missing_texture_ids(new_mesh, mesh[METADATA_KEY])
            if missing:
                ids = ', '.join(f'0x{identifier & 0xffffffff:08X}' for identifier in missing)
                logger.log(
                    f"Mesh {mesh.name}: original named texture slots {ids} are absent from the export. "
                    "Some may have been deliberately disabled; check the material and texture settings.",
                    "Warning", "WARNING",
                )
            restored = restore_metadata(new_mesh, mesh[METADATA_KEY], flow_state, wind_state, refraction_state)
            if not restored:
                source_id = json.loads(mesh[METADATA_KEY]).get('material_id')
                logger.log(
                    f"Mesh {mesh.name} used original material type {source_id}; export uses type {new_mesh.material_id}. "
                    "The original material-specific parameters were not reused because their meaning may differ.",
                    "Warning", "WARNING",
                )
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise ValueError(f"Could not restore imported material data for {mesh.name}: {exc}") from exc

    return new_mesh, per_mesh_bone_data


def create_cdsp_mesh_file(
    meshes_collection: bpy.types.Collection,
    model_name: str,
    filepath: str,
    flip_normals: bool,
    add_skin_mesh: bool = False,
    mip_maps: str = "auto",
    env_cubemap_image: Optional[bpy.types.Image] = None,
):
    """Create a CDspMeshFile from a Collection of Meshes."""
    _cdsp_meshfile = CDspMeshFile()
    _cdsp_meshfile.mesh_count = 0

    mesh_bone_data: List[Dict[str, int]] = []

    try:
        for mesh in meshes_collection.objects:
            if mesh.type == "MESH":
                _mesh, _per_mesh_bone_data = create_mesh(
                    mesh,
                    _cdsp_meshfile.mesh_count,
                    model_name,
                    filepath,
                    flip_normals,
                    add_skin_mesh,
                    mip_maps,
                    env_cubemap_image,
                )
                if _mesh is None:
                    return None, None
                _cdsp_meshfile.meshes.append(_mesh)
                _cdsp_meshfile.mesh_count += 1
                mesh_bone_data.append(_per_mesh_bone_data)
    except Exception as e: # pylint: disable=broad-except
        logger.log(
            f"An error occurred while creating the CDspMeshFile: {e}",
            "Error",
            "ERROR",
        )
        return None, None

    (_cdsp_meshfile.bounding_box_lower_left_corner,
     _cdsp_meshfile.bounding_box_upper_right_corner) = combined_mesh_bounds(_cdsp_meshfile.meshes)

    # Static terrain decals derive their placement from the projection anchors'
    # X/Z minima. Fresh files must use their actual geometry, not a unit square.
    from sr_impex.definitions.base_types import Vector4
    lower=_cdsp_meshfile.bounding_box_lower_left_corner
    upper=_cdsp_meshfile.bounding_box_upper_right_corner
    _cdsp_meshfile.some_points=[Vector4(lower.x,lower.y,lower.z,1.),
        Vector4(upper.x,lower.y,lower.z,1.),Vector4(lower.x,lower.y,upper.z,1.)]

    return _cdsp_meshfile, mesh_bone_data


def create_box_shape(box: bpy.types.Object) -> BoxShape:
    """Create a BoxShape from a Blender Object previously created by create_collision_shape_box_object."""
    # Instantiate the new BoxShape and its sub-components.
    _box_shape = BoxShape()
    _box_shape.coord_system = CMatCoordinateSystem()
    _box_shape.geo_aabox = CGeoAABox()

    # DRS stores game coordinates. The Blender world matrix also contains the
    # GameOrientation display conversion, which the importer will apply again.
    game_matrix = box.matrix_world.copy()
    parent = box.parent
    while parent is not None:
        if parent.type == "EMPTY" and parent.name.startswith("GameOrientation"):
            game_matrix = parent.matrix_world.inverted() @ game_matrix
            break
        parent = parent.parent

    vertices = [v.co.copy() for v in box.data.vertices]
    if len(vertices) < 8:
        raise ValueError("The box object must have at least eight vertices.")

    # Applying rotation bakes the basis into the mesh. Face normals recover
    # it without assuming the importer's vertex ordering (Blender cubes differ).
    normals = []
    for polygon in box.data.polygons:
        normal = polygon.normal.normalized()
        if normal.length > 1e-8 and not any(abs(normal.dot(other)) > 1.0 - 1e-5 for other in normals):
            normals.append(normal)
    if len(normals) != 3 or any(
        abs(normals[first].dot(normals[second])) > 1e-5
        for first in range(3) for second in range(first + 1, 3)
    ):
        raise ValueError(f"Box {box.name!r} must be a rectangular box with three perpendicular axes.")
    axes = []
    for index in range(3):
        normal = max(normals, key=lambda candidate: abs(candidate[index]))
        normals.remove(normal)
        axes.append(normal if normal[index] >= 0.0 else -normal)
    local_basis = Matrix(axes).transposed()
    if local_basis.determinant() < 0.0:
        axes[2].negate()
        local_basis = Matrix(axes).transposed()
    rotation = game_matrix.to_3x3() @ local_basis
    translation = game_matrix.to_translation()

    # Undo the box-specific Z-position flip in import_collision_shapes.
    _box_shape.coord_system.position = Vector3(
        translation.x, translation.y, -translation.z
    )
    # Flatten the 3x3 rotation matrix into a row-major list of 9 floats.
    _box_shape.coord_system.matrix.matrix = [
        rotation[0][0],
        rotation[0][1],
        rotation[0][2],
        rotation[1][0],
        rotation[1][1],
        rotation[1][2],
        rotation[2][0],
        rotation[2][1],
        rotation[2][2],
    ]

    # Project the mesh onto the recovered basis instead of using its world
    # axis-aligned bounds, which would lose an applied rotation.
    local_coordinates = [local_basis.transposed() @ vertex for vertex in vertices]
    min_x = min(v.x for v in local_coordinates)
    min_y = min(v.y for v in local_coordinates)
    min_z = min(v.z for v in local_coordinates)
    max_x = max(v.x for v in local_coordinates)
    max_y = max(v.y for v in local_coordinates)
    max_z = max(v.z for v in local_coordinates)

    _box_shape.geo_aabox.lower_left_corner = Vector3(min_x, min_y, min_z)
    _box_shape.geo_aabox.upper_right_corner = Vector3(max_x, max_y, max_z)

    return _box_shape


def create_sphere_shape(sphere: bpy.types.Object) -> SphereShape:
    """
    Exports a Blender sphere object to a foreign SphereShape.
    """
    # Initialize our export structure
    _sphere_shape = SphereShape()
    _sphere_shape.coord_system = CMatCoordinateSystem()
    _sphere_shape.geo_sphere = CGeoSphere()

    # Ensure the mesh data is up to date.
    mesh = sphere.data
    mesh.calc_loop_triangles()

    # DRS stores game coordinates. Remove the display-only GameOrientation
    # conversion before deriving the primitive from its mesh vertices.
    game_matrix = sphere.matrix_world.copy()
    parent = sphere.parent
    while parent is not None:
        if parent.type == "EMPTY" and parent.name.startswith("GameOrientation"):
            game_matrix = parent.matrix_world.inverted() @ game_matrix
            break
        parent = parent.parent
    vertices_game = [game_matrix @ v.co for v in mesh.vertices]
    if not vertices_game:
        raise ValueError(
            "The sphere object has no vertices to compute a bounding sphere from."
        )

    # Compute the center as the centroid of the vertices.
    # (This works well if the object is a well-formed sphere.)
    center = sum(vertices_game, Vector((0, 0, 0))) / len(vertices_game)

    # Compute the radius as the maximum distance from the center to any vertex.
    radius = max((v - center).length for v in vertices_game)

    # Assign the computed center to the exported coordinate system.
    _sphere_shape.coord_system.position = Vector3(center.x, center.y, center.z)

    # Sphere orientation is not used by the game.
    _sphere_shape.coord_system.matrix.matrix = (
        1.0, 0.0, 0.0,
        0.0, 1.0, 0.0,
        0.0, 0.0, 1.0,
    )

    # Fill in the geometric sphere information.
    _sphere_shape.geo_sphere.radius = radius
    _sphere_shape.geo_sphere.center = Vector3(0, 0, 0)

    return _sphere_shape


def create_cylinder_shape(cylinder: bpy.types.Object) -> CylinderShape:
    """
    Exports a Blender cylinder object to a foreign CylinderShape.
    This function assumes that the cylinder was imported using a 90° X rotation
    and a translation offset of half its height.
    """
    # Initialize our export structure
    _cylinder_shape = CylinderShape()
    _cylinder_shape.coord_system = CMatCoordinateSystem()
    _cylinder_shape.geo_cylinder = CGeoCylinder()

    # Ensure the mesh data is up to date.
    mesh = cylinder.data
    mesh.calc_loop_triangles()

    game_matrix = cylinder.matrix_world.copy()
    parent = cylinder.parent
    while parent is not None:
        if parent.type == "EMPTY" and parent.name.startswith("GameOrientation"):
            game_matrix = parent.matrix_world.inverted() @ game_matrix
            break
        parent = parent.parent

    verts = [game_matrix @ v.co for v in mesh.vertices]
    if not verts:
        raise ValueError("The cylinder object has no vertices to export.")

    # A cap may be one n-gon or many coplanar triangles. Choosing the largest
    # face instead can pick a side wall, and PCA confuses wide and tall cylinders.
    planes = []
    for polygon in mesh.polygons:
        normal = polygon.normal
        point = mesh.vertices[polygon.vertices[0]].co
        for plane_normal, plane_point, indices in planes:
            if (
                normal.dot(plane_normal) > 1.0 - 1e-5
                and abs((point - plane_point).dot(plane_normal)) < 1e-5
            ):
                indices.update(polygon.vertices)
                break
        else:
            planes.append((normal.copy(), point.copy(), set(polygon.vertices)))

    caps = [plane for plane in planes if len(plane[2]) > 4]
    cap_pair = None
    for index, first in enumerate(caps):
        for second in caps[index + 1:]:
            if first[0].dot(second[0]) < -1.0 + 1e-5:
                cap_pair = (first[2], second[2])
                break
        if cap_pair is not None:
            break
    if cap_pair is None:
        raise ValueError(
            f"Cylinder {cylinder.name!r} needs two planar circular caps; "
            "cannot determine its axis from this mesh."
        )

    cap_centers = [
        Vector(tuple(sum(verts[index][axis] for index in indices) / len(indices) for axis in range(3)))
        for indices in cap_pair
    ]
    center = (cap_centers[0] + cap_centers[1]) * 0.5
    cap_offset = cap_centers[0] - cap_centers[1]
    depth = cap_offset.length
    if depth < 1e-8:
        raise ValueError(f"Cylinder {cylinder.name!r} has zero height.")
    axis = cap_offset / depth
    radial_vectors = [
        (vertex - center) - axis * (vertex - center).dot(axis)
        for vertex in verts
    ]
    radius = max(vector.length for vector in radial_vectors)
    if radius < 1e-8:
        raise ValueError(f"Cylinder {cylinder.name!r} has zero radius.")
    # Blender's cylinder generator starts the ring on +Y, not +X. Preserve
    # that phase so untouched imports retain their DRS coordinate-system basis.
    radial_y = next(vector.normalized() for vector in radial_vectors if vector.length > radius * 0.5)
    radial_x = radial_y.cross(axis).normalized()
    mesh_rotation = Matrix(
        (
            (radial_x.x, radial_y.x, axis.x, 0.0),
            (radial_x.y, radial_y.y, axis.y, 0.0),
            (radial_x.z, radial_y.z, axis.z, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
    )

    # In the import, we offset the translation by adding half the depth to Y.
    # So here we subtract that offset to recover the original (foreign) translation.
    foreign_position = center - Vector((0, depth * 0.5, 0))

    # The importer applies this display rotation to Blender's Z-axis cylinder.
    # Remove it to recover the DRS coordinate-system rotation.
    additional_rot = Matrix.Rotation(radians(90), 4, "X")
    foreign_rot = additional_rot.inverted() @ mesh_rotation.to_4x4()
    foreign_rot_3x3 = foreign_rot.to_3x3()

    # Fill in the coordinate system data:
    _cylinder_shape.coord_system.position.x = foreign_position.x
    _cylinder_shape.coord_system.position.y = foreign_position.y
    _cylinder_shape.coord_system.position.z = foreign_position.z

    _cylinder_shape.coord_system.matrix.matrix = (
        foreign_rot_3x3[0][0],
        foreign_rot_3x3[0][1],
        foreign_rot_3x3[0][2],
        foreign_rot_3x3[1][0],
        foreign_rot_3x3[1][1],
        foreign_rot_3x3[1][2],
        foreign_rot_3x3[2][0],
        foreign_rot_3x3[2][1],
        foreign_rot_3x3[2][2],
    )

    # Fill in the geometric cylinder data.
    _cylinder_shape.geo_cylinder.height = depth
    _cylinder_shape.geo_cylinder.radius = radius
    # For the cylinder's center, we use the recovered foreign position.
    _cylinder_shape.geo_cylinder.center.x = foreign_position.x
    _cylinder_shape.geo_cylinder.center.y = foreign_position.y
    _cylinder_shape.geo_cylinder.center.z = foreign_position.z

    return _cylinder_shape


def create_collision_shape(meshes_collection: bpy.types.Collection) -> CollisionShape:
    """Create a Collision Shape from a Collection of Collision Shapes."""
    _collision_shape = CollisionShape()
    collision_collection = get_collection(
        meshes_collection, "CollisionShapes_Collection"
    )
    if collision_collection is None:
        raw=meshes_collection.get('_sr_preserved_collision')
        return CollisionShape().read(BytesIO(bytes.fromhex(raw))) if raw else CollisionShape()
    for child in collision_collection.children:
        if child.name.startswith("Boxes_Collection"):
            if len(child.objects) > 0:
                for box in child.objects:
                    if box.type == "MESH":
                        _collision_shape.box_count += 1
                        _collision_shape.boxes.append(create_box_shape(box))
        if child.name.startswith("Spheres_Collection"):
            if len(child.objects) > 0:
                for sphere in child.objects:
                    if sphere.type == "MESH":
                        _collision_shape.sphere_count += 1
                        _collision_shape.spheres.append(create_sphere_shape(sphere))
        if child.name.startswith("Cylinders_Collection"):
            if len(child.objects) > 0:
                for cylinder in child.objects:
                    if cylinder.type == "MESH":
                        _collision_shape.cylinder_count += 1
                        _collision_shape.cylinders.append(
                            create_cylinder_shape(cylinder)
                        )
    return _collision_shape


def create_skin_info(
    unified_mesh: bpy.types.Mesh,
    meshes_collection: bpy.types.Collection,
    bone_map: Dict[str, Dict[str, int]],
) -> Optional[CSkSkinInfo]:
    """Create CSkSkinInfo by matching vertices in the same space as unified_mesh."""
    skin_info = CSkSkinInfo()
    skin_info.vertex_count = len(unified_mesh.vertices)

    # Build coordinate -> index hashtable (fast path).
    # unified_mesh currently stores object-local coordinates, so matching must stay local too.
    unified_hashtable: dict[tuple[float, float, float], int] = {}
    for v in unified_mesh.vertices:
        key = (
            round(v.co.x, TOL_DIGITS),
            round(v.co.y, TOL_DIGITS),
            round(v.co.z, TOL_DIGITS),
        )
        if key in unified_hashtable:
            logger.log(
                f"Vertices in the unified mesh have indistinguishable rounded positions: {v.co}. "
                "Separate or merge these vertices before export; skin data cannot be matched safely.",
                "Skin Info Error", "ERROR"
            )
            return None
        unified_hashtable[key] = v.index

    # Build KDTree as a robust fallback (handles tiny weld shifts from remove_doubles)
    kd = KDTree(len(unified_mesh.vertices))
    for v in unified_mesh.vertices:
        kd.insert(v.co, v.index)
    kd.balance()

    vertex_data: list[VertexData | None] = [None] * skin_info.vertex_count
    misses = 0
    conflicting = 0

    for obj in meshes_collection.objects:
        if obj.type != "MESH":
            continue
        vgroups = obj.vertex_groups

        for v in obj.data.vertices:
            key = (
                round(v.co.x, TOL_DIGITS),
                round(v.co.y, TOL_DIGITS),
                round(v.co.z, TOL_DIGITS),
            )

            idx = unified_hashtable.get(key)
            if idx is None:
                # KD fallback
                _pos, kd_idx, dist = kd.find(v.co)
                if kd_idx is None or dist > KD_TOL:
                    if misses < 20:  # avoid spam
                        logger.log(
                            f"Vertex {v.index} not found in unified mesh (local: {v.co})",
                            "Warning",
                            "WARNING",
                        )
                    misses += 1
                    continue
                idx = kd_idx

            candidate = {}
            for g in v.groups:
                if g.weight <= 0.0:
                    continue
                bone_name = vgroups[g.group].name
                bone_info = bone_map.get(bone_name)
                if bone_info is None:
                    logger.log(
                        f"Bone {bone_name} not in bone map for vertex {v.index}",
                        "Error",
                        "ERROR",
                    )
                    continue
                bone_id = bone_info["id"]
                candidate[bone_id] = g.weight
            current=vertex_data[idx]
            if current is None:
                vertex_data[idx]=VertexData(bone_indices=list(candidate),weights=list(candidate.values()))
            else:
                existing=dict(zip(current.bone_indices,current.weights))
                if set(existing)!=set(candidate) or any(abs(existing[bone]-weight)>1e-5
                                                        for bone,weight in candidate.items() if bone in existing):
                    conflicting+=1
                    # An empty first occurrence should not discard a weighted
                    # occurrence; otherwise retain the first complete weight set.
                    if not existing and candidate:
                        vertex_data[idx]=VertexData(bone_indices=list(candidate),weights=list(candidate.values()))

    if misses > 20:
        logger.log(
            f"{misses} vertices could not be matched to the unified mesh (after KD fallback).",
            "Warning",
            "WARNING",
        )

    if conflicting:
        logger.log(f"{conflicting} coincident vertices have different bone weights. "
                   "The welded CGeo skin can store only one set at each position; "
                   "the first weighted set is used. Check the collision/query mesh in the editor.",
                   "Skin Weight Conflict", "WARNING")

    # Normalize to 4 influences per vertex (pad/truncate) — unchanged
    for i, vd in enumerate(vertex_data):
        if vd is None:
            vertex_data[i] = VertexData(
                bone_indices=[0, 0, 0, 0], weights=[0.0, 0.0, 0.0, 0.0]
            )
            continue
        if len(vd.weights) > 4:
            order = sorted(
                range(len(vd.weights)), key=lambda k: vd.weights[k], reverse=True
            )[:4]
            vd.bone_indices = [vd.bone_indices[k] for k in order]
            vd.weights = [vd.weights[k] for k in order]
        while len(vd.bone_indices) < 4:
            vd.bone_indices.append(0)
            vd.weights.append(0.0)

    skin_info.vertex_data = vertex_data  # type: ignore[assignment]
    return skin_info


def create_skeleton(
    armature_object: bpy.types.Object,
    bone_map: Dict[str, Dict[str, Optional[int]]],
) -> CSkSkeleton:
    csk_skeleton = CSkSkeleton()
    csk_skeleton.version = int(armature_object.data.get(SKELETON_VERSION, 3))
    csk_skeleton.bone_count = 0
    csk_skeleton.bone_matrix_count = 0
    csk_skeleton.bones = []
    csk_skeleton.bone_matrices = []

    # bones are ordered by their version number, starting with the lowest version number
    unordered_bones = []
    identities = export_bone_identities(armature_object.data.bones, bones_list)
    if SUPER_PARENT in armature_object.data:
        csk_skeleton.super_parent.matrix = tuple(armature_object.data[SUPER_PARENT])
        identity = tuple(value for row in Matrix.Identity(4) for value in row)
        if tuple(csk_skeleton.super_parent.matrix) != identity:
            csk_skeleton.version = 3  # Only v3 can represent a nonidentity SuperParent.
    for bone in armature_object.data.bones:
        version = identities[bone.name]["key"]
        # Insert the bone into the list, sorted by version number
        unordered_bones.append((bone.name, version))
    # Sort the bones by version number
    unordered_bones.sort(key=lambda x: x[1])

    # Loop the sorted bones and fill the bones array
    for bone_name, version in unordered_bones:
        drs_bone = Bone()
        armature_bone: bpy.types.Bone = armature_object.data.bones[bone_name]
        drs_bone.name = identities[bone_name]["name"]
        drs_bone.name_length = len(drs_bone.name.encode("utf-8"))
        drs_bone.version = version
        drs_bone.identifier = bone_map[bone_name]["id"]
        drs_bone.child_count = len(armature_bone.children)
        # Child IDs taken from bone_map
        drs_bone.children = [
            bone_map[child.name]["id"] for child in armature_bone.children
        ]
        original_children = armature_bone.get(SOURCE_CHILDREN)
        if (original_children is not None and
                armature_bone.get(SOURCE_INDEX) == drs_bone.identifier and
                all(child.get(SOURCE_INDEX) == bone_map[child.name]["id"]
                    for child in armature_bone.children) and
                sorted(original_children) == sorted(drs_bone.children)):
            drs_bone.children = list(original_children)
        csk_skeleton.bones.append(drs_bone)
        csk_skeleton.bone_count += 1

    for bone_name, _ in sorted(bone_map.items(), key=lambda item: item[1]["id"]):
        # Get the Bone from the armature object
        armature_bone: bpy.types.Bone = armature_object.data.bones[bone_name]
        if armature_bone is None:
            logger.log(
                f"Bone {bone_name} not found in armature object. Skipping it.",
                "Error",
                "ERROR",
            )
            continue
        # Get the matrix from the armature object
        rest_mat = armature_bone.matrix_local.copy()
        rot = rest_mat.to_3x3()
        loc = rest_mat.to_translation()
        vec_3 = -(rot.inverted() @ loc)
        vec_0 = rot[0].copy()
        vec_1 = rot[1].copy()
        vec_2 = rot[2].copy()
        # Blender reconstructs orientation from head/tail/roll and can round it.
        # Preserve the original engine inverse reference if the rest bone is untouched.
        imported_rest = armature_bone.get(IMPORTED_REST)
        original_xyz = armature_bone.get(INV_REF_XYZ)
        current_rest = tuple(value for row in rest_mat for value in row)
        if (imported_rest is not None and tuple(imported_rest) == current_rest and
                original_xyz is not None and len(original_xyz) == 12):
            vec_0, vec_1, vec_2, vec_3 = (
                Vector(original_xyz[i:i + 3]) for i in range(0, 12, 3)
            )

        bone_vertex_0 = BoneVertex()
        bone_vertex_0.position = Vector3(vec_0.x, vec_0.y, vec_0.z)
        # Check for the parent bone, if it exists
        if armature_bone.parent is not None:
            parent_bone_name = armature_bone.parent.name
            parent_bone_id = bone_map.get(parent_bone_name, {}).get("id", -1)
            if parent_bone_id == -1:
                logger.log(
                    f"Parent Bone {parent_bone_name} not found in bone map for vertex {bone_name}. Skipping unused bone.",
                    "Warning",
                    "WARNING",
                )
                parent_bone_id = -1
            bone_vertex_0.parent = parent_bone_id
        else:
            bone_vertex_0.parent = -1  # Root bone has no parent

        bone_vertex_1 = BoneVertex()
        bone_vertex_1.position = Vector3(vec_1.x, vec_1.y, vec_1.z)
        # Here we need the index of the bone in our csk_skeleton.bones Array
        bone_name = armature_bone.name
        bone_index = next(
            (i for i, b in enumerate(csk_skeleton.bones) if b.identifier == bone_map[bone_name]["id"]),
            None,
        )
        if bone_index is None:
            logger.log(
                f"Bone {bone_name} not found in csk_skeleton.bones. Skipping it.",
                "Error",
                "ERROR",
            )
            continue
        # We need to get the bone index from the csk_skeleton.bones array
        bone_vertex_1.parent = bone_index

        bone_vertex_2 = BoneVertex()
        bone_vertex_2.position = Vector3(vec_2.x, vec_2.y, vec_2.z)
        extra_words = armature_bone.get(EXTRA_WORDS, (0, 0))
        bone_vertex_2.parent = int(extra_words[0])

        bone_vertex_3 = BoneVertex()
        bone_vertex_3.position = Vector3(vec_3.x, vec_3.y, vec_3.z)
        bone_vertex_3.parent = int(extra_words[1])

        bone_matrix = BoneMatrix()
        bone_matrix.bone_vertices = [
            bone_vertex_0,
            bone_vertex_1,
            bone_vertex_2,
            bone_vertex_3,
        ]

        csk_skeleton.bone_matrices.append(bone_matrix)
        csk_skeleton.bone_matrix_count += 1

    return csk_skeleton


def create_animation_set(model_name: str, armature_object: bpy.types.Object, bone_map, source_collection_for_blob: bpy.types.Collection | None = None,) -> AnimationSet:
    """
    Build an AnimationSet for export from the AnimationSetJSON blob.
    Anything not present in the blob falls back to defaults.
    Reads from the provided collection (export copy) if given.
    """
    def _read_blob(col: bpy.types.Collection) -> dict:
        data = col.get(ANIM_BLOB_KEY)
        if not data:
            return {}
        try:
            b = json.loads(data)
            if not isinstance(b, dict):
                return {}
            # ensure lists exist
            b.setdefault("mode_keys", [])
            b.setdefault("marker_sets", [])
            return b
        except Exception:  # noqa: BLE001
            return {}

    # -- defaults compatible with existing exporter ------------------------------------------------
    anim = AnimationSet()
    anim.version = 6
    anim.revision = 6
    anim.subversion = 2
    anim.has_atlas = 2
    anim.atlas_count = 0
    anim.ik_atlases = []
    anim.mode_animation_keys = []
    anim.mode_animation_key_count = 0

    # Match the runtime constructors, including attributes absent in old revisions.
    from sr_impex.utilities.animation_profiles import BASIC_DEFAULTS
    for name, value in BASIC_DEFAULTS.items():
        setattr(anim, 'allign_to_terrain' if name == 'align_to_terrain' else name, value)

    # ---- try to read blob from the active model --------------------------------------------------
    col = source_collection_for_blob
    if not col:
        # fallback (should not happen in our export path)
        alc = bpy.context.view_layer.active_layer_collection.collection if bpy.context and bpy.context.view_layer else None
        col = alc if isinstance(alc, bpy.types.Collection) else None
    blob = _read_blob(col) if col else {}

    # top-level scalars
    def _bget(name, default):  # small helper with type coercion
        val = blob.get(name, default)
        return val if val is not None else default

    anim.default_run_speed = float(_bget("default_run_speed", anim.default_run_speed))
    anim.default_walk_speed = float(
        _bget("default_walk_speed", anim.default_walk_speed)
    )
    anim.mode_change_type = int(_bget("mode_change_type", anim.mode_change_type))
    anim.hovering_ground = int(_bget("hovering_ground", anim.hovering_ground))
    anim.fly_bank_scale = float(_bget("fly_bank_scale", anim.fly_bank_scale))
    anim.fly_accel_scale = float(_bget("fly_accel_scale", anim.fly_accel_scale))
    anim.fly_hit_scale = float(_bget("fly_hit_scale", anim.fly_hit_scale))
    anim.allign_to_terrain = int(_bget("align_to_terrain", anim.allign_to_terrain))

    # ---- Mode Keys ------------------------------------------------------------------------------
    mode_keys = blob.get("mode_keys", []) or []
    for mkd in mode_keys:
        try:
            mk = ModeAnimationKey()
            # keep legacy header values that the writer expects
            mk.type = 6
            mk.length = 11
            mk.file = "Battleforge"
            mk.unknown = 2
            mk.unknown2 = 3
            mk.unknown3 = 3

            mk.vis_job = int(mkd.get("vis_job", 0) or 0)
            mk.special_mode = int(mkd.get("special_mode", 0) or 0)

            mk.animation_set_variants = []
            mk.variant_count = 0

            for vd in mkd.get("variants", []) or []:
                # skip empty variants
                fil = (vd.get("file") or "").strip()
                if not fil or fil == "NONE":
                    continue
                # Ensure the file ends with .ska
                if not fil.endswith(".ska"):
                    fil += ".ska"

                var = AnimationSetVariant()
                var.version = 7
                var.weight = int(vd.get("weight", 100) or 0)
                var.start = float(vd.get("start", 0.0) or 0.0)
                var.end = float(vd.get("end", 1.0) or 1.0)
                var.length = len(fil)
                var.allows_ik = int(vd.get("allows_ik", 1))
                var.force_no_blend = bool(int(vd.get("force_no_blend", 0)))
                var.file = fil

                mk.animation_set_variants.append(var)

            mk.variant_count = len(mk.animation_set_variants)
            # only append keys that have at least one valid variant
            if mk.variant_count > 0:
                anim.mode_animation_keys.append(mk)
        except Exception:  # noqa: BLE001
            # ignore individual bad keys; continue with the rest
            continue

    anim.mode_animation_key_count = len(anim.mode_animation_keys)

    # ---- Marker sets -----------------------------------------------------------------
    anim.animation_marker_sets = []
    anim.animation_marker_count = 0

    marker_sets_blob = blob.get("marker_sets") or []
    for msd in marker_sets_blob:
        try:
            name = (msd.get("file") or "").strip()
            if not name:
                # nothing usable
                continue

            ms = AnimationMarkerSet()
            ms.anim_id = int(msd.get("anim_id", 0) or 0)
            ms.name = name
            ms.length = len(ms.name)

            raw_id = msd.get("animation_marker_id")
            ms.animation_marker_id = preserve_animation_crc(raw_id, name)

            ms.animation_markers = []
            for md in msd.get("markers") or []:
                am = AnimationMarker()
                am.is_spawn_animation = int(md.get("is_spawn_animation", 0) or 0)
                am.time = float(md.get("time", 0.0) or 0.0)

                # accept both "direction/position" and legacy "dir/pos" keys
                dir3 = md.get("direction")
                if dir3 is None:
                    dir3 = md.get("dir", [0.0, 0.0, 1.0])
                pos3 = md.get("position")
                if pos3 is None:
                    pos3 = md.get("pos", [0.0, 0.0, 0.0])

                am.direction = Vector3(
                    x=float(dir3[0] if len(dir3) > 0 else 0.0),
                    y=float(dir3[1] if len(dir3) > 1 else 0.0),
                    z=float(dir3[2] if len(dir3) > 2 else 0.0),
                )
                am.position = Vector3(
                    x=float(pos3[0] if len(pos3) > 0 else 0.0),
                    y=float(pos3[1] if len(pos3) > 1 else 0.0),
                    z=float(pos3[2] if len(pos3) > 2 else 0.0),
                )

                ms.animation_markers.append(am)
            ms.marker_count = len(ms.animation_markers)

            anim.animation_marker_sets.append(ms)
        except Exception:
            # be conservative; skip broken entries
            continue

    anim.animation_marker_count = len(anim.animation_marker_sets)

    anim.uk_ints = [int(word) for word in blob.get("ik_transform_words", [])]
    if len(anim.uk_ints)%3:raise ValueError('IK transform scale entries require joint/translation/rotation triples')
    if armature_object:
        from sr_impex.utilities.skeleton_metadata import remap_joint_index
        for index in range(0,len(anim.uk_ints),3):
            anim.uk_ints[index]=remap_joint_index(armature_object,anim.uk_ints[index],bone_map)
    anim.uk_len = len(anim.uk_ints) // 3

    # ---- IK Atlases ----------------------------------------------------------------------
    # Its always empty in the blob but we already imported them in the normal procedure and maybe we have new ones later
    atlases = collect_ik_atlases_from_blender(armature_object, bone_map)
    anim.ik_atlases = atlases
    anim.atlas_count = len(atlases)


    # Auto-discover only for legacy models without authored AnimationSet data.
    # An explicit empty set (or unassigned starter layout) must stay empty.
    if not blob:
        # previous behavior: pick actions by name and synthesize a single key
        all_actions = get_actions()
        available_action: list[str] = []
        if len(all_actions) == 1:
            available_action.append(all_actions[0])
        elif len(all_actions) > 1:
            for a in all_actions:
                base = a.replace(".ska", "")
                if base == model_name or "_idle" in base:
                    available_action.append(a)

        if available_action:
            mk = ModeAnimationKey()
            mk.type = 6
            mk.length = 11
            mk.file = "Battleforge"
            mk.unknown = 2
            mk.unknown2 = 3
            mk.vis_job = 0
            mk.unknown3 = 3
            mk.unknown4 = 0
            mk.animation_set_variants = []
            for a in available_action:
                fil = a if a.endswith(".ska") else (a + ".ska")
                var = AnimationSetVariant()
                var.version = 4
                var.weight = 100 // max(1, len(available_action))
                var.start = 0.0
                var.end = 1.0
                var.length = len(fil)
                var.file = fil
                var.allows_ik = 1
                mk.animation_set_variants.append(var)
            mk.variant_count = len(mk.animation_set_variants)
            anim.mode_animation_keys = [mk]
            anim.mode_animation_key_count = 1
        else:
            logger.log(
                "No AnimationSet blob found (or it had no valid variants), and no suitable Actions in the scene.",
                "Error",
                "ERROR",
            )

    return anim


def create_animation_timings(source_collection=None) -> Optional[AnimationTimings]:
    """
    Build AnimationTimings for export from the AnimationSetJSON blob.
    Returns None if no timings are present so the caller can skip writing.
    """

    # -- locate the active top-level DRSModel_* collection ------------
    def _active_top_drsmodel() -> bpy.types.Collection | None:
        alc = (
            bpy.context.view_layer.active_layer_collection.collection
            if bpy.context and bpy.context.view_layer
            else None
        )
        if not isinstance(alc, bpy.types.Collection):
            return None
        if not alc.name.startswith("DRSModel_"):
            return None
        for top in bpy.context.scene.collection.children:
            if top == alc:
                return alc
        return None

    # -- read the JSON blob from the collection -----------------------
    def _read_blob(col: bpy.types.Collection) -> dict:
        data = col.get(ANIM_BLOB_KEY)
        if not data:
            return {}
        try:
            b = json.loads(data)
            # timings lives alongside mode_keys/marker_sets in this blob
            b.setdefault("timings", [])
            return b
        except Exception:
            return {}

    col = source_collection or _active_top_drsmodel()
    if not col:
        return None

    blob = _read_blob(col)
    return blob_to_animationtimings(blob)


def create_bone_map(
    armature_object: bpy.types.Object,
) -> Dict[str, Dict[str, Optional[int]]]:
    """Create a bone map from the armature object."""
    # We need to start at the root bone and go down the hierarchy
    bone_map = {}
    source_indices = [bone.get(SOURCE_INDEX, -1) for bone in armature_object.data.bones]
    if (sorted(source_indices) == list(range(len(source_indices))) and
            all(not bone.parent or bone.parent[SOURCE_INDEX] < bone[SOURCE_INDEX]
                for bone in armature_object.data.bones)):
        for bone in sorted(armature_object.data.bones, key=lambda bone: bone[SOURCE_INDEX]):
            bone_map[bone.name] = {"id": bone[SOURCE_INDEX],
                                   "parent": bone.parent[SOURCE_INDEX] if bone.parent else -1}
        return bone_map
    root_bones = [bone for bone in armature_object.data.bones if not bone.parent]
    if not root_bones:
        logger.log("No root bone found in the armature.", "Error", "ERROR")
        return bone_map
    index = 0

    def traverse_bone(bone: bpy.types.Bone, parent_id: Optional[int]):
        nonlocal index
        current_id = index
        # Save the current bone with its id and its parent's id (None for the root)
        bone_map[bone.name] = {"id": current_id, "parent": parent_id}
        index += 1
        # Traverse children, passing the current bone's id as the parent id
        for child in bone.children:
            traverse_bone(child, current_id)

    for root_bone in root_bones:
        traverse_bone(root_bone, -1)
    return bone_map


def prepare_export_skin_weights(mesh_object, bone_names):
    """Normalize up to four skeleton influences on the temporary export mesh.

    Vertex groups used for masks or other Blender modifiers are not bone
    influences. Remove them only from this export copy, so they cannot displace
    a bone when limiting weights or enter either DRS skin representation.
    Returns counts for artist-facing diagnostics; unweighted vertices are not
    assigned a guessed bone.
    """
    groups=mesh_object.vertex_groups
    removed=[group.name for group in groups if group.name not in bone_names]
    for group in list(groups):
        if group.name not in bone_names:groups.remove(group)
    limited=normalized=unweighted=0
    for vertex in mesh_object.data.vertices:
        influences=sorted(((membership.group,membership.weight) for membership in vertex.groups
                           if membership.weight>0.0),key=lambda item:(-item[1],item[0]))
        if not influences:
            unweighted+=1
            continue
        selected=influences[:4]
        total=sum(weight for _,weight in selected)
        if len(influences)>4:
            limited+=1
            for index,_ in influences[4:]:groups[index].remove([vertex.index])
        if abs(total-1.0)>1e-6:
            normalized+=1
            for index,weight in selected:groups[index].add([vertex.index],weight/total,'REPLACE')
    return {'removed_groups':removed,'limited':limited,'normalized':normalized,'unweighted':unweighted}


def update_mesh_file_root_reference(
    cdsp_mesh_file: CDspMeshFile, mesh_bone_data: List[Dict[str, int]]
) -> CDspMeshFile:
    """Update the mesh file root reference."""
    for i, mesh in enumerate(cdsp_mesh_file.meshes):
        # Get the bone data for this mesh
        per_mesh_bone_data = mesh_bone_data[i]
        # Check if the bone data is valid
        if not per_mesh_bone_data:
            continue
        # Get the SkinningMeshData (revision 12), regardless of stream slot index
        skinning_mesh_data = next(
            (stream for stream in mesh.mesh_data if stream.revision == 12),
            None,
        )
        if skinning_mesh_data is None:
            continue
        root_ref = per_mesh_bone_data["root_ref"]
        for vertex in skinning_mesh_data.vertices:
            if not vertex.bone_indices:
                continue
            for slot in range(min(4, len(vertex.bone_indices))):
                if vertex.bone_indices[slot] == -1:
                    vertex.bone_indices[slot] = root_ref
    return cdsp_mesh_file


def create_cdrw_locator_list(source_collection: bpy.types.Collection) -> CDrwLocatorList:
    def _empty(version: int = 5) -> CDrwLocatorList:
        return CDrwLocatorList(magic=0, version=int(version or 5), length=0, slocators=[])

    if not source_collection:
        return _empty()

    raw = source_collection.get(BLOB_KEY)
    if raw:
        blob = json.loads(raw)
        if "locators" in blob:
            cdrw = blob_to_cdrw(blob)
            cdrw.length = len(cdrw.slocators or [])
            if not getattr(cdrw, "version", None):
                cdrw.version = int(blob.get("version", 5) or 5)
            if not getattr(cdrw, "magic", None):
                cdrw.magic = 0
            return cdrw

    logger.log(
        f"Failed to read CDrwLocatorList blob from collection {source_collection.name}. Returning empty locator list!!!",
        "Warning",
        "WARNING",
    )
    return _empty()


def create_effect_set(file_name: str, source_collection_copy: bpy.types.Collection) -> EffectSet:
    """
    Create EffectSet for export:
    - If the model collection has an EffectSet blob → convert blob back to DRS.
    - Else create an empty set seeded with a deterministic checksum from filename.
    """
    raw = source_collection_copy.get(EFFECT_BLOB_KEY)
    if raw:
        try:
            blob = json.loads(raw)
            return _blob_to_effectset(blob)
        except Exception as e:  # noqa: BLE001
            logger.log(
                f"Failed to read EffectSet blob from collection {source_collection_copy.name}: {e}. Falling back to empty EffectSet with checksum.",
                "Warning",
                "WARNING",
            )

    # fallback: empty EffectSet with checksum
    new_effect_set = EffectSet()
    new_effect_set.type = 12
    crc_file_name = zlib.crc32(file_name.encode("utf-8")) & 0xFFFFFFFF
    new_effect_set.checksum = f"sr-{crc_file_name}-0" # TODO check if we need to change the zero here
    new_effect_set.checksum_length = len(new_effect_set.checksum)
    new_effect_set.skel_effekts = []
    return new_effect_set


def _ska_names_from_blob(col: bpy.types.Collection) -> list[str]:
    raw = col.get(ANIM_BLOB_KEY)
    if not raw:
        return []
    try:
        b = json.loads(raw)
    except Exception:
        return []
    names: list[str] = []
    for mk in b.get("mode_keys", []) or []:
        for v in mk.get("variants", []) or []:
            fil = (v.get("file") or "").strip()
            if not fil:
                continue
            if fil.lower().endswith(".ska"):
                fil = fil[:-4]
            names.append(fil)

    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def resolve_source_ska(current_collection, source_name, context, library=None):
    """Same unloaded-clip resolution for export and its preflight."""
    from pathlib import Path
    source_path=current_collection.get('_bmg_source_path','')
    if not source_name.lower().endswith('.ska'):source_name+='.ska'
    from sr_impex.blender.asset_resolution import library as model_library
    from sr_impex.utilities.effect_assets import Asset
    library=library or model_library(context,source_path)
    relative=Asset(Path(source_path).name,Path(source_path)) if source_path else None
    source=library.resolve(source_name,relative).materialize(
        Path(bpy.utils.user_resource('DATAFILES',path='sr_impex/scale_export',create=True)))
    return source,library


def export_ska_actions_all(
    folder_path: str,
    current_collection: bpy.types.Collection,
    context: bpy.types.Context,
    ska_name_map: dict[str, str] | None = None,
    export_tangents: bool = True,
    armature: bpy.types.Object = None,
    model_scale: float = 1.,
):
    """Export every referenced clip; preserve unloaded SKAs instead of guessing an Action."""
    from sr_impex.utilities.helpers import _collect_ska_references
    references=_collect_ska_references(current_collection)
    originals={_norm_ska_key(name):original for name,original in references if original}
    ska_basenames = list(dict.fromkeys(name[:-4] if name.lower().endswith('.ska') else name
                                     for name,_ in references))
    if not ska_basenames:
        return

    scale_library=None
    for base in ska_basenames:
        base = (base or "").strip()
        if not base:
            continue

        # Never substitute a similarly named clip while resizing unloaded SKAs.
        act_name = _resolve_action_from_blob_name(current_collection, base+'.ska',strict=True)

        export_key = _norm_ska_key(base)
        final_base = (ska_name_map or {}).get(export_key) or base
        if not act_name:
            from pathlib import Path
            from sr_impex.utilities.model_size import scale_ska
            source_name=originals.get(export_key) or base+'.ska'
            source,scale_library=resolve_source_ska(current_collection,source_name,context,scale_library)
            ska=SKA().read(str(source));scale_ska(ska,model_scale)
            output=Path(folder_path)/(final_base if final_base.lower().endswith('.ska') else final_base+'.ska')
            output.parent.mkdir(parents=True,exist_ok=True)
            ska.write(str(output))
            continue

        export_ska(context, os.path.join(folder_path, final_base), act_name,
                   export_tangents=export_tangents, armature=armature,model_scale=model_scale)


def _isolated_export(function):
    from functools import wraps
    @wraps(function)
    def run(context,*args,**kwargs):
        selected=list(context.selected_objects);active=context.view_layer.objects.active
        cursor=context.scene.cursor.location.copy()
        # Blender edit/origin operators act on selected objects, not only the
        # active export copy. Never leave source meshes in that selection.
        for obj in selected:obj.select_set(False)
        try:return function(context,*args,**kwargs)
        finally:
            for obj in list(context.selected_objects):obj.select_set(False)
            for obj in selected:
                if bpy.data.objects.get(obj.name)==obj:obj.select_set(True)
            if active and bpy.data.objects.get(active.name)==active:context.view_layer.objects.active=active
            context.scene.cursor.location=cursor
    return run


def save_drs(context,filepath,split_mesh_by_uv_islands=True,flip_normals=False,keep_debug_collections=False,
             model_type='StaticObjectNoCollision',model_name='',export_all_ska_actions=True,
             set_model_name_prefix='none',auto_fix_quad_faces=True,export_tangents=True,mip_maps='auto',
             source_root=None,dependency_mode='CUSTOM',show_summary=True,preview_textures=None):
    """Validate and stage a complete model package before publishing any files."""
    from pathlib import Path
    import tempfile,shutil
    from sr_impex.utilities.artist_context import find_model
    from sr_impex.blender.export_validation import refresh_report
    from sr_impex.blender.external_resources import package_resources
    root=source_root or find_model(context,kind='DRS')
    if root is None:return {'CANCELLED'}
    destination=Path(filepath).with_suffix('.drs').resolve()
    issues=refresh_report(context,root,model_type=model_type,include_skas=export_all_ska_actions,filepath=str(destination))
    if any(i.severity=='ERROR' for i in issues):
        for issue in issues:
            if issue.severity=='ERROR':logger.log(issue.message,'Export Check','ERROR')
        return {'CANCELLED'}
    try:
        with tempfile.TemporaryDirectory(prefix='sr-model-package-') as temporary:
            stage=Path(temporary)/(destination.parent.name or 'export');stage.mkdir()
            used_textures = {}
            token = _preview_textures.set((preview_textures, used_textures) if preview_textures is not None else None)
            try:
                result=_save_drs_content(context,str(stage/destination.name),split_mesh_by_uv_islands,
                    flip_normals,keep_debug_collections,model_type,model_name or destination.stem,export_all_ska_actions,
                    set_model_name_prefix,auto_fix_quad_faces,export_tangents,mip_maps,root)
            finally:
                _preview_textures.reset(token)
            if result!={'FINISHED'}:return result
            generated=stage/((model_name or destination.stem)+'.drs')
            package_resources(context,root,stage,[(generated.name,root.get('_bmg_source_path',''))],
                dependency_mode,{'mip_maps':mip_maps,'auto_fix_quad_faces':auto_fix_quad_faces,'split_mesh_by_uv_islands':split_mesh_by_uv_islands,'export_all_ska_actions':export_all_ska_actions},generated.stem)
            destination.parent.mkdir(parents=True,exist_ok=True)
            for path in sorted(stage.rglob('*'),key=lambda p:(p==generated,str(p))):
                if path.is_file():
                    target=destination.parent/path.relative_to(stage)
                    target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
            if preview_textures is not None:
                preview_textures.clear()
                preview_textures.update(used_textures)
    except Exception as exc:
        report=context.window_manager.sr_model_report;report.root=root
        issue=report.issues.add();issue.severity='ERROR';issue.message='External resources: '+str(exc)
        if show_summary:
            logger.log(str(exc),'Package Export Error','ERROR');logger.display()
        return {'CANCELLED'}
    if show_summary:
        logger.log('Model package exported successfully.','Export Complete','INFO');logger.display()
    return {'FINISHED'}


@_isolated_export
@isolated_names
def _save_drs_content(
    context: bpy.types.Context,
    filepath: str,
    split_mesh_by_uv_islands: bool,
    flip_normals: bool,
    keep_debug_collections: bool,
    model_type: str,
    model_name: str,
    export_all_ska_actions: bool,
    set_model_name_prefix: str,
    auto_fix_quad_faces: bool,
    export_tangents: bool = True,
    mip_maps: str = "auto",
    source_root=None,
):
    """Save the DRS file."""
    from pathlib import Path
    output_path = Path(filepath).resolve()
    if any(parent.name.lower() == 'unpack' for parent in output_path.parents):
        logger.log('Choose an export folder outside the unpacked source assets.', 'Export Error', 'ERROR')
        return abort(keep_debug_collections, None)
    # === PRE-VALIDITY CHECKS =================================================
    # Ensure active collection is valid
    from sr_impex.utilities.artist_context import find_model
    source_collection = source_root or find_model(context,kind='DRS')
    if source_collection is None:
        logger.log('Select a mesh belonging to one Skylords model before exporting.', 'Export Error', 'ERROR')
        return abort(keep_debug_collections,None)
    from sr_impex.blender.model_size import factor as size_factor,ensure as ensure_size
    from sr_impex.blender.export_validation import check_export
    issues,mesh_count,triangle_count=check_export(context,source_collection,model_type,export_all_ska_actions,filepath=filepath)
    from sr_impex.blender.model_check import store_report
    if hasattr(context.window_manager,'sr_model_report'):store_report(context,source_collection,issues,mesh_count,triangle_count)
    if any(issue.severity=='ERROR' for issue in issues):
        for issue in issues:
            if issue.severity=='ERROR':logger.log(issue.message,'Export Check','ERROR')
        return abort(keep_debug_collections,None)
    model_size=size_factor(source_collection)
    if model_size!=1.:ensure_size(source_collection)
    if model_size!=1. and model_type.startswith('Animated'):export_all_ska_actions=True
    if not verify_collections(source_collection, model_type):
        return abort(keep_debug_collections, None)

    # Create a safe copy of the collection for export
    try:
        source_collection_copy = copy(context.scene.collection, source_collection)
        source_collection_copy.name += ".copy"
    except Exception as e:  # pylint: disable=broad-except
        logger.log(f"Failed to duplicate collection: {e}. Type {type(e)}", "ERROR")
        return abort(keep_debug_collections, None)

    if RESOURCE_META in source_collection:
        source_collection_copy[RESOURCE_META] = source_collection[RESOURCE_META]

    # Copy the AnimationSet blob from the source into the export copy (full fidelity)
    try:
        raw_blob = source_collection.get(ANIM_BLOB_KEY)
        if raw_blob:
            source_collection_copy[ANIM_BLOB_KEY] = raw_blob
    except Exception:
        pass

    # Copy the EffectSet blob from the source into the export copy (full fidelity)
    try:
        raw_effect_blob = source_collection.get(EFFECT_BLOB_KEY)
        if raw_effect_blob:
            source_collection_copy[EFFECT_BLOB_KEY] = raw_effect_blob
    except Exception:
        pass

    # Copy the action resolution map so blob names can still be resolved on the copy
    try:
        raw_action_map = source_collection.get("_drs_action_map")
        if raw_action_map:
            source_collection_copy["_drs_action_map"] = raw_action_map
    except Exception:
        pass

    # Copy the CDrwLocatorList blob from the source into the export copy (full fidelity)
    try:
        raw_cdrw_blob = source_collection.get(BLOB_KEY)
        if raw_cdrw_blob:
            source_collection_copy[BLOB_KEY] = raw_cdrw_blob
    except Exception:
        pass

    # === MESH PREPARATION =====================================================
    meshes_collection = get_collection(source_collection_copy, "Meshes_Collection")
    if auto_fix_quad_faces:
        try:
            triangulate(meshes_collection)
        except Exception as e:  # pylint: disable=broad-except
            logger.log(f"Error during triangulation: {e}", "Triangulation Error", "ERROR")
            return abort(keep_debug_collections, source_collection_copy)

    if not verify_mesh_vertex_count(meshes_collection):
        logger.log(
            "Model verification failed: one or more meshes are invalid or exceed vertex limits.",
            "Model Verification Error",
            "ERROR",
        )
        return abort(keep_debug_collections, source_collection_copy)

    if split_mesh_by_uv_islands:
        try:
            split_meshes_by_uv_islands(meshes_collection)
        except Exception as e:  # pylint: disable=broad-except
            logger.log(
                f"Error splitting meshes by UV islands: {e}", "UV Island Error", "ERROR"
            )
            return abort(keep_debug_collections, source_collection_copy)

    # Check if there is an Armature in the Collection
    armature_object = None
    add_skin_mesh = False
    bone_map: Dict[str, Dict[str, Optional[int]]] = {}
    # get the Armature_Collection
    armature_collection = None
    for child in source_collection_copy.children:
        if "Armature_Collection" in child.name:
            armature_collection = child
            break
    if armature_collection is None and model_type in [
        "AnimatedObjectNoCollision",
        "AnimatedObjectCollision",
        "AnimatedUnit",
    ]:
        logger.log(
            "No Armature_Collection found in the Collection. If this is a skinned model, the animation export will fail. Please add an Armature_Collection to the Collection.",
            "Error",
            "ERROR",
        )
        return abort(keep_debug_collections, source_collection_copy)
    # Get the armature object from the Armature_Collection, but avoid the "*Control_Rig" armature
    if model_type in ["AnimatedObjectNoCollision", "AnimatedObjectCollision", "AnimatedUnit"]:
        try:
            for obj in armature_collection.objects:
                if obj.type == "ARMATURE" and "Control_Rig" not in obj.name:
                    armature_object = obj
                    add_skin_mesh = True
                    bone_map = create_bone_map(armature_object)
                    for mesh_obj in meshes_collection.objects:
                        if mesh_obj.type == 'MESH':
                            result=prepare_export_skin_weights(mesh_obj,set(bone_map))
                            if result['limited'] or result['normalized'] or result['unweighted'] or result['removed_groups']:
                                logger.log(f"{mesh_obj.name}: export copy skin weights: "
                                    f"{result['limited']} vertices limited to four bones, "
                                    f"{result['normalized']} normalized, {result['unweighted']} unweighted; "
                                    f"{len(result['removed_groups'])} non-bone groups excluded.",
                                    'Skin Weights', 'WARNING')
                    break
            if armature_object is None:
                logger.log(
                    "No Armature found in the Collection. If this is a skinned model, the animation export will fail. Please add an Armature to the Collection.",
                    "Error",
                    "ERROR",
                )
                return abort(keep_debug_collections, source_collection_copy)
        except Exception as e:  # pylint: disable=broad-except
            logger.log(f"Error processing armature: {e}", "Armature Error", "ERROR")
            return abort(keep_debug_collections, source_collection_copy)

    try:
        bake_export_mesh_coordinates(context,meshes_collection)
    except Exception as e:  # pylint: disable=broad-except
        logger.log(f"Error converting export meshes to game coordinates: {e}", "Transform Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)

    # === Action name strategy for export =========================================
    export_prefix: str | None
    if set_model_name_prefix == "model_name":
        export_prefix = model_name
    elif set_model_name_prefix == "folder_name":
        export_prefix = os.path.basename(os.path.dirname(filepath))
        # assure there are no spaces
        export_prefix = export_prefix.replace(" ", "_")
    elif set_model_name_prefix == "none":
        export_prefix = ""
    else:  # keep_existing
        export_prefix = None

    # Build name mapping once so AnimationSet, EffectSet and SKA files share consistent naming
    ska_name_map = build_ska_export_name_map(source_collection_copy, export_prefix,strict=True) if export_all_ska_actions else {}
    animation_crc_map = {}

    # === CREATE DRS STRUCTURE =================================================
    folder_path = os.path.dirname(filepath)
    env_cubemap_image = get_environment_cubemap_image(source_collection_copy)

    new_drs_file: DRS = DRS(model_type=model_type)
    try:
        unified_mesh = create_unified_mesh(meshes_collection)
    except Exception as e:  # pylint: disable=broad-except
        logger.log(f"Error creating unified mesh: {e}", "Unified Mesh Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)

    # Generate the CDspMeshFile
    try:
        cdsp_mesh_file, mesh_bone_data = create_cdsp_mesh_file(
            meshes_collection,
            model_name,
            folder_path,
            flip_normals,
            add_skin_mesh,
            mip_maps,
            env_cubemap_image,
        )
        from sr_impex.utilities.resource_editing import preserve_mesh_file_layout
        if cdsp_mesh_file is not None:preserve_mesh_file_layout(source_collection_copy,cdsp_mesh_file)
        if cdsp_mesh_file is None:
            logger.log("Failed to create CDspMeshFile.", "Mesh File Error", "ERROR")
            return abort(keep_debug_collections, source_collection_copy)
    except Exception as e:  # pylint: disable=broad-except
        logger.log(f"Error creating CDspMeshFile: {e}", "Mesh File Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)

    nodes = InformationIndices[model_type]
    for node in nodes:
        if node == "CGeoMesh":
            new_drs_file.cgeo_mesh = create_cgeo_mesh(unified_mesh)
            new_drs_file.push_node_infos("CGeoMesh", new_drs_file.cgeo_mesh)
        elif node == "CGeoOBBTree":
            new_drs_file.cgeo_obb_tree = create_cgeo_obb_tree(unified_mesh)
            new_drs_file.push_node_infos("CGeoOBBTree", new_drs_file.cgeo_obb_tree)
        elif node == "CDspJointMap":
            new_drs_file.cdsp_joint_map = create_cdsp_joint_map(
                add_skin_mesh, mesh_bone_data, bone_map
            )
            new_drs_file.push_node_infos("CDspJointMap", new_drs_file.cdsp_joint_map)
            # Update CDspMeshFile with the RootReference in subMeshes
            if add_skin_mesh:
                cdsp_mesh_file = update_mesh_file_root_reference(
                    cdsp_mesh_file, mesh_bone_data
                )
        elif node == "CDspMeshFile":
            new_drs_file.cdsp_mesh_file = cdsp_mesh_file
            new_drs_file.push_node_infos("CDspMeshFile", new_drs_file.cdsp_mesh_file)
        elif node == "DrwResourceMeta":
            new_drs_file.drw_resource_meta = DrwResourceMeta()
            if RESOURCE_META in source_collection_copy:
                meta = json.loads(source_collection_copy[RESOURCE_META])
                new_drs_file.drw_resource_meta.version = int(meta["version"])
                new_drs_file.drw_resource_meta.resource_class = int(meta["resource_class"])
                new_drs_file.drw_resource_meta.hash = meta["identifier"]
                if "raw_hex" in meta:
                    new_drs_file.drw_resource_meta._opaque_raw = bytes.fromhex(meta["raw_hex"])
                if "trailing_hex" in meta:
                    new_drs_file.drw_resource_meta._trailing_bytes = bytes.fromhex(meta["trailing_hex"])
            new_drs_file.push_node_infos(
                "DrwResourceMeta", new_drs_file.drw_resource_meta
            )
        elif node == "collisionShape":
            new_drs_file.collision_shape = create_collision_shape(
                source_collection_copy
            )
            new_drs_file.push_node_infos("collisionShape", new_drs_file.collision_shape)
        elif node == "CSkSkinInfo":
            new_drs_file.csk_skin_info = create_skin_info(
                unified_mesh, meshes_collection, bone_map
            )
            if new_drs_file.csk_skin_info is None:
                logger.log("Failed to create CSkSkinInfo.", "Skin Info Error", "ERROR")
                return abort(keep_debug_collections, source_collection_copy)
            new_drs_file.push_node_infos("CSkSkinInfo", new_drs_file.csk_skin_info)
        elif node == "CSkSkeleton":
            new_drs_file.csk_skeleton = create_skeleton(armature_object, bone_map)
            if new_drs_file.csk_skeleton is None:
                logger.log("Failed to create CSkSkeleton.", "Skeleton Error", "ERROR")
                return abort(keep_debug_collections, source_collection_copy)
            new_drs_file.push_node_infos("CSkSkeleton", new_drs_file.csk_skeleton)
        elif node == "AnimationSet":
            # Empty Set and use external EntityEditor
            new_drs_file.animation_set = create_animation_set(model_name, armature_object, bone_map, source_collection_copy)
            from sr_impex.utilities.resource_editing import preserve_metadata
            new_drs_file.animation_set = preserve_metadata(source_collection_copy,'AnimationSet',
                new_drs_file.animation_set,armature_object,bone_map)
            if new_drs_file.animation_set is None:
                logger.log(
                    "Failed to create AnimationSet.", "Animation Set Error", "ERROR"
                )
                return abort(keep_debug_collections, source_collection_copy)
            try:
                animation_crc_map.update(_apply_ska_name_map_to_animation_set(new_drs_file.animation_set, ska_name_map))
            except Exception as e:
                logger.log(
                    f"Warning: failed to apply SKA name map to AnimationSet: {e}",
                    "Warning",
                    "WARNING",
                )
            # Fox for Animated Object -> No Markers, hasAtlas = 1, allow only modekeys with visJob = 0
            if model_type in ["AnimatedObjectNoCollision", "AnimatedObjectCollision"]:
                new_drs_file.animation_set.has_atlas = 1
                new_drs_file.animation_set.animation_marker_count = 0
                new_drs_file.animation_set.animation_marker_sets = []
                # Filter mode keys
                filtered_keys = [
                    mk
                    for mk in new_drs_file.animation_set.mode_animation_keys
                    if mk.vis_job == 0
                ]
                new_drs_file.animation_set.mode_animation_keys = filtered_keys
                new_drs_file.animation_set.mode_animation_key_count = len(
                    filtered_keys
                )
            new_drs_file.push_node_infos("AnimationSet", new_drs_file.animation_set)
        elif node == "AnimationTimings":
            # Empty Set and use external EntityEditor
            new_drs_file.animation_timings = create_animation_timings(source_collection_copy)
            from sr_impex.utilities.resource_editing import preserve_metadata
            new_drs_file.animation_timings = preserve_metadata(source_collection_copy,'AnimationTimings',new_drs_file.animation_timings)
            if new_drs_file.animation_timings is None:
                logger.log(
                    "Failed to create AnimationTimings.",
                    "Animation Timings Error",
                    "ERROR",
                )
                return abort(keep_debug_collections, source_collection_copy)
            # Fix Timing if only an Animated Object -> no Timings at all
            if model_type in ["AnimatedObjectNoCollision", "AnimatedObjectCollision"]:
                new_drs_file.animation_timings.version = 3
                new_drs_file.animation_timings.animation_timings = []
                new_drs_file.animation_timings.animation_timing_count = 0
            new_drs_file.push_node_infos(
                "AnimationTimings", new_drs_file.animation_timings
            )
        elif node == "CDrwLocatorList":
            new_drs_file.cdrw_locator_list = create_cdrw_locator_list(
                source_collection_copy
            )
            from sr_impex.utilities.resource_editing import preserve_metadata
            new_drs_file.cdrw_locator_list = preserve_metadata(source_collection_copy,'CDrwLocatorList',new_drs_file.cdrw_locator_list)
            from sr_impex.utilities.skeleton_metadata import remap_locator_joints
            remap_locator_joints(source_collection_copy,new_drs_file.cdrw_locator_list,armature_object,bone_map)
            if new_drs_file.cdrw_locator_list is None:
                logger.log(
                    "Failed to create CDrwLocatorList.",
                    "Locator List Error",
                    "ERROR",
                )
                return abort(keep_debug_collections, source_collection_copy)
            new_drs_file.push_node_infos(
                "CDrwLocatorList", new_drs_file.cdrw_locator_list
            )
        elif node == "EffectSet":
            new_drs_file.effect_set = create_effect_set(model_name + ".drs", source_collection_copy)
            from sr_impex.utilities.resource_editing import preserve_metadata
            new_drs_file.effect_set = preserve_metadata(source_collection_copy,'EffectSet',new_drs_file.effect_set)
            if new_drs_file.effect_set is None:
                logger.log(
                    "Failed to create EffectSet.", "Effect Set Error", "ERROR"
                )
                return abort(keep_debug_collections, source_collection_copy)

            try:
                _apply_ska_name_map_to_effect_set(new_drs_file.effect_set, ska_name_map)
            except Exception as e:
                logger.log(
                    f"Warning: failed to apply SKA name map to EffectSet: {e}",
                    "Warning",
                    "WARNING",
                )

            new_drs_file.push_node_infos("EffectSet", new_drs_file.effect_set)
        elif node == "CGeoPrimitiveContainer":
            pass  # Nothing happens here
        else:
            logger.log(
                f"Node {node} is not a valid DRS node!",
                "Error",
                "ERROR",
            )
            return abort(keep_debug_collections, source_collection_copy)

    _remap_timing_animation_crcs(new_drs_file.animation_timings, animation_crc_map)
    new_drs_file.update_offsets()

    # === SAVE THE DRS FILE ====================================================
    try:
        import tempfile
        from sr_impex.utilities.resource_editing import apply_node_policy,preserve_opaque_nodes,source_bytes
        from sr_impex.utilities.resource_container import preserve_node_texts
        destination=Path(folder_path)/(model_name+'.drs')
        with tempfile.TemporaryDirectory(prefix='sr-drs-validate-') as staging:
            candidate=Path(staging)/destination.name
            new_drs_file.save(str(candidate))
            patched=apply_node_policy(candidate.read_bytes(),source_collection_copy)
            patched=preserve_opaque_nodes(patched,source_collection_copy)
            original=source_bytes(source_collection_copy)
            if original:
                patched=preserve_node_texts(patched,original)
            from sr_impex.utilities.model_size import scale_export_metadata
            collision_from_scene=any(c.name.startswith('CollisionShapes_Collection') and
                any(o.type=='MESH' for o in c.all_objects) for c in source_collection.children)
            patched=scale_export_metadata(patched,model_size,collision_from_scene)
            candidate.write_bytes(patched)
            DRS().read(str(candidate))
    except ExportError as e:
        logger.log(str(e), "Export Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)
    except Exception as e:
        logger.log(f"Unexpected error during save: {e}", "Export Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)

    # === Export of SKA Actions ==============================================
    try:
        if export_all_ska_actions and model_type in [
            "AnimatedObjectNoCollision",
            "AnimatedObjectCollision",
            "AnimatedUnit",
        ]:
            # Namen & Prefix kommen jetzt ausschließlich aus dem Blob
            with tempfile.TemporaryDirectory(prefix='sr-ska-export-') as staging:
                export_ska_actions_all(staging, source_collection_copy, context, ska_name_map,
                                      export_tangents=export_tangents,model_scale=model_size,armature=armature_object)
                for clip in Path(staging).rglob('*.ska'):
                    SKA().read(str(clip))
                for clip in Path(staging).rglob('*.ska'):
                    output=Path(folder_path)/clip.relative_to(staging)
                    output.parent.mkdir(parents=True,exist_ok=True)
                    output.write_bytes(clip.read_bytes())
        destination.write_bytes(patched)
    except Exception as e:  # pylint: disable=broad-except
        logger.log(f"Error exporting SKA actions: {e}", "SKA Export Error", "ERROR")
        return abort(keep_debug_collections, source_collection_copy)


    # === CLEANUP & FINALIZE ===================================================
    if not keep_debug_collections:
        bpy.data.collections.remove(source_collection_copy)

    # Cleanup
    new_drs_file = None
    unified_mesh = None
    meshes_collection = None
    armature_object = None
    source_collection_copy = None

    return {"FINISHED"}


# endregion
