"""Write MHWI_EQUIPMENT_V4 beside the MOD3 whose bytes it describes."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
from tempfile import TemporaryDirectory

import numpy as np

from .shape_samples import ShapeExportError


MIB = 1024 * 1024
BLOCK_LIMIT = 32 * MIB
CONTAINER_LIMIT = 64 * MIB


def check_limit(value, limit, label):
    if value > limit:
        raise ShapeExportError(f"{label}: {value} exceeds {limit}")


def write_block(output, raw, ordinal, record, samples):
    start_pos = output.tell()

    def line(text):
        encoded = text.encode('utf-8')
        check_limit(len(encoded), 16384, "V4 line bytes")
        check_limit(output.tell() - start_pos + len(encoded) + 1, BLOCK_LIMIT, "V4 block bytes")
        check_limit(output.tell() + len(encoded) + 1, CONTAINER_LIMIT, "V4 container bytes")
        output.write(encoded + b'\n')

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
    pos_hash = hashlib.sha256(positions.tobytes()).hexdigest()
    idx_hash = hashlib.sha256(triangles.tobytes()).hexdigest()
    check_limit(len(deltas), 1024, "key count")
    dense = 0
    line(f"0 {ordinal} {record} {offset} {before} {index_base} {first} "
            f"{count} {indices} {vb_size} {ib_size} {stride} {pos_hash} {idx_hash} {len(deltas)}")
    for name, delta in deltas.items():
        if (not name or any(ord(c) < 32 or ord(c) == 127 for c in name)
                or delta.shape != (count, 3) or not np.isfinite(delta).all()):
            raise ShapeExportError(f"Invalid name or displacement for key {name!r}")
        check_limit(len(name.encode("utf-8")), 4096, "key name bytes")
        changed = np.flatnonzero(delta.any(axis=1))
        title = json.dumps(name, ensure_ascii=False)
        if len(changed):
            dense += count * 12
            check_limit(dense, 64 * MIB, "indexed displacements")
        line(title + (' indexed' if len(changed) else ' all 0 0 0'))
        for i in changed:
            line(f"{i} " + ' '.join(format(v, '.9g') for v in delta[i]))
        line('end')
    return output.tell() - start_pos


def publish(files):
    # All prepared files and backups live on the same volume as their target.
    # Restore the previous set if a later rename fails (e.g. a locked file).
    changed = []
    try:
        for dest, staged in files:
            backup = None
            if dest.exists():
                backup = files[0][1].parent / ('backup-' + str(len(changed)))
                shutil.copy2(dest, backup)
            staged.replace(dest)
            changed.append((dest, backup))
    except OSError:
        for dest, backup in reversed(changed):
            if backup:
                backup.replace(dest)
            else:
                dest.unlink()
        raise


def write_joint(path, owner, mod3, records, write_mod3):
    path = Path(path)
    directory = path.parent
    dest = path.with_suffix(".mhwishape")
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / '.mhwi-joint-export.lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ShapeExportError(f"Another export is using {lock}. If Blender exited unexpectedly, inspect the files before removing the lock.")
    try:
        with TemporaryDirectory(dir=directory) as staging:
            if dest.exists() or dest.is_symlink():
                with dest.open('rb') as old:
                    header = old.readline(128)
                if dest.is_symlink() or not re.fullmatch(rb"MHWI_EQUIPMENT_V4 " + owner.encode('ascii') +
                                                         rb" [0-9]{1,5}\r?\n", header):
                    raise ShapeExportError(f"Cannot replace {dest}: existing file is not owned by this collection")
            staged_model = Path(staging) / path.name
            write_mod3(mod3, str(staged_model))
            check_limit(staged_model.stat().st_size, 64 * MIB, "MOD3 bytes")
            raw = staged_model.read_bytes()
            table, = struct.unpack_from('<Q', raw, 72)
            meshes = [mesh for group in mod3.meshDict.values() for mesh in group]
            if len(meshes) != struct.unpack_from('<H', raw, 8)[0]:
                raise ShapeExportError("Serialized MOD3 record count differs")
            blocks = []
            body_path = Path(staging) / 'blocks.tmp'
            with body_path.open('wb') as body:
                ordinal = 0
                for record, mesh in enumerate(meshes):
                    lod, = struct.unpack_from('<H', raw, table + record * 80 + 8)
                    if lod != mesh.meshInfo.lod:
                        raise ShapeExportError(f"Serialized LOD differs at record {record}")
                    if lod & 1:
                        if mesh in records:
                            length = write_block(body, raw, ordinal, record, records[mesh])
                            blocks.append(f"{ordinal} {length}\n")
                        ordinal += 1
            header = (f"MHWI_EQUIPMENT_V4 {owner} {len(blocks)}\n" + ''.join(blocks)).encode('ascii')
            check_limit(len(header) + body_path.stat().st_size, CONTAINER_LIMIT, "V4 container bytes")
            staged_shape = Path(staging) / dest.name
            with staged_shape.open('wb') as shape, body_path.open('rb') as body:
                shape.write(header)
                shutil.copyfileobj(body, shape)
            publish([(path, staged_model), (dest, staged_shape)])
            return len(blocks)
    finally:
        lock.rmdir()
