"""Write MHWI_EQUIPMENT_V2 against the bytes emitted by this MOD3 export."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
from tempfile import TemporaryDirectory

import numpy as np

from .shape_samples import ShapeExportError


MODEL = re.compile(r"pl/[fm]_equip/[a-z0-9_-]+/(helm|body|arm|wst|leg)/mod/[a-z0-9_-]+\.mod3")
SLOTS = {'helm': 'head', 'body': 'body', 'arm': 'arms', 'wst': 'waist', 'leg': 'legs'}


def equipment_target(path, fallback):
    model = '/'.join(path.parts[-6:]).lower()
    if MODEL.fullmatch(model):
        return model, path.parents[5] / 'plugins' / 'MHWI-BlendShape'
    model = fallback.replace('\\', '/').strip().lower()
    if not MODEL.fullmatch(model):
        raise ShapeExportError("Export under pl/f_equip or pl/m_equip, or specify the game's equipment resource path")
    return model, path.parent / 'MHWI-BlendShape'


def shape_text(raw, model, ordinal, record, samples):
    table, vb, ib = struct.unpack_from('<3Q', raw, 72)
    at = table + record * 80
    count, = struct.unpack_from('<H', raw, at + 2)
    stride = raw[at + 14]
    index_base, offset, _, first, indices, before = struct.unpack_from('<6I', raw, at + 16)
    vb_size, = struct.unpack_from('<Q', raw, 24)
    ib_size = 2 * struct.unpack_from('<I', raw, 16)[0]
    start = offset + (before + index_base) * stride
    if (stride < 12 or start + count * stride > vb_size or vb + vb_size > ib
            or (first + indices) * 2 > ib_size or ib + ib_size > len(raw)):
        raise ShapeExportError(f"Invalid MOD3 ranges in record {record}")
    positions = np.ndarray((count, 3), '<f4', raw, vb + start, (stride, 4))
    triangles = np.frombuffer(raw, '<u2', indices, ib + 2 * first)
    expected_positions, expected_faces, deltas = samples
    if (not np.isfinite(positions).all() or not np.array_equal(positions, expected_positions)
            or not np.array_equal(triangles.astype(np.int32) - index_base, expected_faces)):
        raise ShapeExportError(f"Serialized vertices or triangles differ at LOD 0/{ordinal}")
    slot = SLOTS[MODEL.fullmatch(model).group(1)]
    pos_hash = hashlib.sha256(positions.tobytes()).hexdigest()
    idx_hash = hashlib.sha256(triangles.tobytes()).hexdigest()
    rows = [f"MHWI_EQUIPMENT_V2 {slot} {model} 0 {ordinal} {record} {offset} {before} {index_base} {first} "
            f"{count} {indices} {vb_size} {ib_size} {stride} {pos_hash} {idx_hash} {len(deltas)}"]
    for name, delta in deltas.items():
        if (not name or any(ord(c) < 32 or ord(c) == 127 for c in name)
                or delta.shape != (count, 3) or not np.isfinite(delta).all()):
            raise ShapeExportError(f"Invalid name or displacement for key {name!r}")
        changed = np.flatnonzero(delta.any(axis=1))
        title = json.dumps(name, ensure_ascii=False)
        rows.append(title + (' indexed' if len(changed) else ' all 0 0 0'))
        for i in changed:
            rows.append(f"{i} " + ' '.join(format(v, '.9g') for v in delta[i]))
        rows.append('end')
    return '\n'.join(rows) + '\n'


def publish(files, obsolete):
    # All prepared files and backups live on the same volume as their target.
    # Restore the previous set if a later rename fails (e.g. a locked file).
    changed = []
    try:
        changes = files + [(path, None) for path in obsolete]
        for dest, staged in changes:
            backup = None
            if dest.exists():
                backup = files[0][1].parent / ('backup-' + str(len(changed)))
                shutil.copy2(dest, backup)
            if staged is None:
                dest.unlink()
            else:
                staged.replace(dest)
            changed.append((dest, backup))
    except OSError:
        for dest, backup in reversed(changed):
            if backup:
                shutil.copy2(backup, dest)
            else:
                dest.unlink()
        raise


def write_joint(path, model, directory, mod3, records, write_mod3):
    path = Path(path)
    tag = hashlib.sha256(model.encode()).hexdigest()[:12]
    prefix = f"mhwi-{Path(model).stem}-{tag}-lod0-"
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / (prefix + 'export.lock')
    try:
        lock.mkdir()
    except FileExistsError:
        raise ShapeExportError(f"Another export is using {lock}. If Blender exited unexpectedly, inspect the files before removing the lock.")
    try:
        with TemporaryDirectory(dir=path.parent) as model_tmp, TemporaryDirectory(dir=directory) as shapes_tmp:
            staged_model = Path(model_tmp) / path.name
            write_mod3(mod3, str(staged_model))
            raw = staged_model.read_bytes()
            table, = struct.unpack_from('<Q', raw, 72)
            meshes = [mesh for group in mod3.meshDict.values() for mesh in group]
            if len(meshes) != struct.unpack_from('<H', raw, 8)[0]:
                raise ShapeExportError("Serialized MOD3 record count differs")
            files = [(path, staged_model)]
            ordinal = 0
            for record, mesh in enumerate(meshes):
                lod, = struct.unpack_from('<H', raw, table + record * 80 + 8)
                if lod != mesh.meshInfo.lod:
                    raise ShapeExportError(f"Serialized LOD differs at record {record}")
                if lod & 1:
                    if mesh in records:
                        dest = directory / f"{prefix}{ordinal}.mhwishape"
                        staged = Path(shapes_tmp) / dest.name
                        staged.write_bytes(shape_text(raw, model, ordinal, record, records[mesh]).encode('utf-8'))
                        files.append((dest, staged))
                    ordinal += 1
            owned = set()
            for old in directory.glob(prefix + '*.mhwishape'):
                if not re.fullmatch(re.escape(prefix) + r'\d+\.mhwishape', old.name):
                    continue
                with old.open('rb') as stream:
                    header = stream.readline(1024).split()
                if len(header) < 3 or header[0] != b'MHWI_EQUIPMENT_V2' or header[2] != model.encode():
                    raise ShapeExportError(f"Conflicting shape file: {old}")
                owned.add(old)
            publish(files, sorted(owned.difference(dest for dest, _ in files)))
            return len(files) - 1
    finally:
        lock.rmdir()
