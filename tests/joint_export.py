"""Run with blender -b --factory-startup --python-exit-code 1 -P tests/joint_export.py [-- CHECKER.exe]."""
import addon_utils
import bmesh
import bpy
import errno
from hashlib import sha256
from mathutils import Matrix
import importlib
import numpy as np
from pathlib import Path
import struct
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


checkout = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(checkout.parent))
sys.dont_write_bytecode = True
checker = Path(sys.argv[sys.argv.index('--') + 1]) if '--' in sys.argv else None
float_reader = checker.with_name('equipment_shape_file.exe') if checker else None


def collection(name, parent):
    col = bpy.data.collections.new(name)
    parent.children.link(col)
    return col


def mesh_obj(name, col, vertices, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    uv = mesh.uv_layers.new()
    for loop in mesh.loops:
        point = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (point.x + (2 if loop.index in (3, 4, 5) else 0), point.y)
    obj = bpy.data.objects.new(name, mesh)
    col.objects.link(obj)
    return obj


def run(path, **options):
    return bpy.ops.mhw_mod3.export_mhw_mod3(filepath=str(path), exportShapeKeys=True, **options)


def file_hashes(directory):
    return {file.name: sha256(file.read_bytes()).digest() for file in directory.iterdir() if file.is_file()}


def blocks(path):
    with path.open('rb') as stream:
        magic, owner, count = stream.readline().split()
        assert magic == b'MHWI_EQUIPMENT_V4' and len(owner) == 32
        index = [tuple(map(int, stream.readline().split())) for _ in range(int(count))]
        result = {ordinal: stream.read(size).decode('utf-8').splitlines() for ordinal, size in index}
        assert not stream.read() and len(result) == len(index)
        return result


def verify_offsets(root, shape, ordinal, *keys):
    if checker:
        reference = shape.with_name(f'{shape.stem}-lod0-{ordinal}.f32')
        reference.write_bytes(np.asarray(keys, dtype='<f4').tobytes())
        subprocess.run([str(float_reader), str(root), '--block', str(shape), str(ordinal)], check=True)
        reference.unlink()


def verify_pair(model, shape, ordinal):
    raw = model.read_bytes()
    rows = blocks(shape)[ordinal]
    h = rows[0].split()
    assert h[:2] == ['0', str(ordinal)] and len(h) == 15
    table, vb, ib = struct.unpack_from('<3Q', raw, 72)
    at = table + 80 * int(h[2])
    count, = struct.unpack_from('<H', raw, at + 2)
    sub, offset, _, first, indices, before = struct.unpack_from('<6I', raw, at + 16)
    stride = raw[at + 14]
    pos = np.ndarray((count, 3), '<f4', raw, vb + offset + stride * (before + sub), (stride, 4))
    triangles = np.frombuffer(raw, '<u2', indices, ib + 2 * first).astype(int).reshape(-1, 3) - sub
    # Independently classify the coincident cloth layers by their incident faces.
    # The UV seam splits the positive side, while the negative layer has its own key motion.
    origins = set(np.flatnonzero((pos == 0).all(axis=1)))
    assert len(origins) >= 3, (pos, triangles)
    touched = {}
    for face in triangles:
        for i in origins.intersection(face):
            touched[i] = 25 if pos[face, 0].max() > 0 else -50
    assert set(touched) == origins and list(touched.values()).count(25) >= 2 and -50 in touched.values()
    start = rows.index('"袖口" indexed') + 1
    delta = {int(parts[0]): tuple(map(float, parts[1:])) for parts in
             (line.split() for line in rows[start:rows.index('end', start)])}
    assert delta == {i: (v, 0, 0) for i, v in touched.items()}, (delta, touched)
    assert '"zero" all 0 0 0' in rows
    expected = np.zeros((count, 3))
    for vertex, x in touched.items():
        expected[vertex, 0] = x
    verify_offsets(model.parents[5], shape, ordinal, expected, np.zeros_like(expected))
    if checker:
        subprocess.run([str(checker), str(model.parents[5]), str(shape)], check=True)


def main(root):
    col = collection("f_body014_0000.mod3", bpy.context.scene.collection)
    col['~TYPE'] = 'MHW_MOD3_COLLECTION'
    lod = collection('LOD 0 - body', col)
    scene = bpy.context.scene
    scene.mhw_mod3_toolpanel.exportMod3Collection = col
    col['MHWI_Equipment_Path'] = 'obsolete/invalid/ignored'
    obj = mesh_obj("Group_0_Sub_0__cloth", lod,
                   [(0,0,0), (1,0,0), (1,1,0), (0,1,0), (0,0,0), (-1,0,0), (0,-1,0)],
                   [(0,1,2), (0,2,3), (4,5,6)])
    obj.shape_key_add(name='Basis')
    sleeve = obj.shape_key_add(name='袖口', from_mix=False)
    sleeve.data[0].co.x += .25
    sleeve.data[4].co.x -= .5
    obj.shape_key_add(name='zero', from_mix=False)
    sleeve.value = .6
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    path = root / 'pl/f_equip/pl014_0000/body/mod/f_body014_0000.mod3'
    path.parent.mkdir(parents=True)
    shapes = path.parent
    assert run(path) == {'FINISHED'}
    assert 'equipmentPath' not in bpy.ops.mhw_mod3.export_mhw_mod3.get_rna_type().properties
    shape, = shapes.glob('*.mhwishape')
    verify_pair(path, shape, 0)
    first_bytes = shape.read_bytes()
    assert abs(sleeve.value - .6) < 1e-6

    # Reorder vertices, edit the mesh, and insert a new record ahead of it.
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(obj.data)
    edge = next(e for e in bm.edges if all(v.co.x < 0 or v.co.y < 0 for v in e.verts))
    bmesh.ops.subdivide_edges(bm, edges=[edge], cuts=1)
    bmesh.update_edit_mesh(obj.data)
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.mesh.sort_elements(type='REVERSE', elements={'VERT'})
    bpy.ops.object.mode_set(mode='OBJECT')
    assert len(obj.data.shape_keys.reference_key.data) == 8
    point = next(i for i,v in enumerate(obj.data.shape_keys.reference_key.data) if v.co.x == -1)
    for key in obj.data.shape_keys.key_blocks:
        key.data[point].co.x -= .5
    front = collection("LOD ALL - first", col)
    trim = mesh_obj("Group_1_Sub_0__trim", front, [(0,0,0),(1,0,0),(0,1,0)], [(0,1,2)])
    trim.shape_key_add(name='Basis')
    trim_key = trim.shape_key_add(name='袖口', from_mix=False)
    for vertex in trim_key.data:
        vertex.co.x += .125
    unrelated = shapes / 'author.txt'
    unrelated.write_text('keep')
    assert run(path) == {'FINISHED'}
    trim_shape = shape
    assert shape == path.with_suffix('.mhwishape') and set(blocks(shape)) == {0,1}
    verify_pair(path, shape, 1)
    verify_offsets(root, trim_shape, 0, [(12.5, 0, 0)] * 3)
    if checker:
        subprocess.run([str(checker), str(root), str(trim_shape), str(shape)], check=True)
        current = shape.read_bytes()
        shape.write_bytes(first_bytes)
        rejected = subprocess.run([str(checker), str(root), str(shape)], capture_output=True)
        assert rejected.returncode == 1 and b'base_mismatch' in rejected.stderr, rejected.stderr
        shape.write_bytes(current)

    previous = file_hashes(shapes)
    mirror = obj.modifiers.new('mirror-test', 'MIRROR')
    try:
        run(path)
    except RuntimeError as error:
        assert obj.name in str(error) and 'mirror-test' in str(error), error
    else:
        raise AssertionError("unsupported modifier was accepted")
    obj.modifiers.remove(mirror)
    assert previous == file_hashes(shapes)
    assert abs(sleeve.value - .6) < 1e-6 and bpy.context.view_layer.objects.active == obj
    assert not any(c.name.startswith('MHWI export work') for c in bpy.data.collections)

    # Fail only after both the MOD3 and first sidecar have changed on disk.
    replace = Path.replace
    obj.location.y = 1
    trim_key.data[0].co.z += 1
    def fail_sidecar(src, dest):
        if dest == shape:
            partial = file_hashes(shapes)
            assert partial[path.name] != previous[path.name] and partial[shape.name] == previous[shape.name]
            raise PermissionError("locked sidecar")
        return replace(src, dest)
    with patch.object(Path, 'replace', fail_sidecar):
        try:
            run(path)
        except RuntimeError as error:
            assert 'locked sidecar' in str(error), error
        else:
            raise AssertionError("failed publish was accepted")
    assert previous == file_hashes(shapes)
    assert unrelated.read_text() == 'keep'

    # Once the volume is full even restoring the old MOD3 by copying can fail.
    # Renaming its existing backup must suffice.
    copy_file = shutil.copy2
    def full_after_model(src, dest):
        if src == trim_shape or dest == path:
            raise OSError(errno.ENOSPC, "no space for a copy")
        return copy_file(src, dest)
    with patch.object(shutil, 'copy2', full_after_model):
        try:
            run(path)
        except RuntimeError as error:
            assert 'no space for a copy' in str(error), error
        else:
            raise AssertionError("failed backup was accepted")
    assert file_hashes(shapes) == previous
    obj.location.y = 0

    # The sharp diagonal by itself splits the two copies of the positive layer.
    for edge in obj.data.edges:
        coords = [obj.data.shape_keys.reference_key.data[i].co for i in edge.vertices]
        edge.use_edge_sharp = any(v.length == 0 for v in coords) and any(v.x == v.y == 1 for v in coords)
    for loop in obj.data.loops:
        v = obj.data.shape_keys.reference_key.data[loop.vertex_index].co
        obj.data.uv_layers.active.data[loop.index].uv = (v.x, v.y)
    assert run(path, autoSolveRepeatedUVs=False) == {'FINISHED'}
    verify_pair(path, shape, 1)
    obj.hide_viewport = True
    try:
        assert run(path, autoSolveRepeatedUVs=False) == {'FINISHED'}
        verify_pair(path, shape, 1)
    finally:
        obj.hide_viewport = False

    bpy.data.objects.remove(trim, do_unlink=True)
    col.name = 'Renamed equipment collection'
    assert run(path) == {'FINISHED'}
    assert set(blocks(shape)) == {0}
    verify_pair(path, trim_shape, 0)
    work = root / 'author workspace'
    work.mkdir()
    assert run(work / 'cloth.mod3') == {'FINISHED'}
    assert (work / 'cloth.mhwishape').read_bytes() == trim_shape.read_bytes()

    # An ordinary model export remains independent of sidecar generation.
    ordinary = work / 'ordinary.mod3'
    before = file_hashes(work)
    assert bpy.ops.mhw_mod3.export_mhw_mod3(filepath=str(ordinary)) == {'FINISHED'}
    assert ordinary.is_file() and file_hashes(work) == {**before, ordinary.name: sha256(ordinary.read_bytes()).digest()}
    print('PASS: UV and sharp splits, coincident layers, reordering, stale pair, rollback, ordinary MOD3')


def check_deformed_quad(root):
    col = collection("quad.mod3", bpy.context.scene.collection)
    col['~TYPE'] = 'MHW_MOD3_COLLECTION'
    bpy.context.scene.mhw_mod3_toolpanel.exportMod3Collection = col
    obj = mesh_obj("Group_0_Sub_0__quad", col,
                   [(0,0,0), (2,0,0), (2,1,0), (0,1,0)], [(0,1,2,3)])
    obj.shape_key_add(name='Basis')
    key = obj.shape_key_add(name='lift', from_mix=False)
    key.data[1].co.z = 2
    group = obj.vertex_groups.new(name='mask')
    group.add([1], .5, 'REPLACE')
    key.vertex_group = group.name
    obj.modifiers.new("Smooth example", 'SMOOTH').factor = .25
    obj.scale = (2, 1, 3)
    obj.rotation_euler.z = .3
    obj.location = (3, 2, -1)
    def reference(weight, local=False):
        key.value = weight
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        if local:
            return np.array([tuple(v.co) for v in evaluated.data.vertices])
        matrix = Matrix.Scale(100, 4) @ Matrix.Rotation(-np.pi/2, 4, 'X') @ obj.matrix_world
        return np.array([tuple(matrix @ v.co) for v in evaluated.data.vertices])
    base = reference(0)
    expected = reference(1) - base
    local_delta = reference(1, local=True) - reference(0, local=True)
    rotation = Matrix.Rotation(-np.pi/2, 4, 'X')
    linear = (Matrix.Scale(100, 4) @ rotation @ obj.matrix_world).to_3x3()
    exact = [np.asarray(linear) @ delta for delta in local_delta]
    # Pose the skin after taking the independent bind-space reference.
    bones = bpy.data.armatures.new('test-rig')
    rig = bpy.data.objects.new('test-rig', bones)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    bone = bones.edit_bones.new('MhBone_000')
    bone.head, bone.tail = (0,0,0), (0,1,0)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones['MhBone_000'].location.x = 4
    weights = obj.vertex_groups.new(name='MhBone_000')
    weights.add(list(range(4)), 1, 'REPLACE')
    skin = obj.modifiers.new('skin', 'ARMATURE')
    skin.object = rig
    assert np.max(np.abs(reference(0) - base)) > 100
    key.value = .6
    work = root / 'author workspace'
    other = file_hashes(work)
    path = work / 'my-quad.mod3'
    col['MHWI_Equipment_Path'] = 'pl/f_equip/pl777_0000/body/mod/old.mod3'
    assert run(path) == {'FINISHED'}
    shape, = [p for p in work.glob('*.mhwishape') if p.name not in other]
    lines = blocks(shape)[0]
    h = lines[0].split()
    assert h[:3] == ['0', '0', '0'] and int(h[8]) == 6
    raw = path.read_bytes()
    vb, = struct.unpack_from('<Q', raw, 80)
    pos = np.ndarray((4,3), '<f4', raw, vb, (int(h[11]),4))
    got = np.zeros((4,3))
    for row in lines[2:-1]:
        i, *xyz = row.split()
        got[int(i)] = list(map(float, xyz))
    ordered_reference = []
    for i, point in enumerate(pos):
        matches = np.flatnonzero(np.all(np.isclose(base, point, rtol=0, atol=.0001), axis=1))
        assert len(matches) == 1
        np.testing.assert_allclose(got[i], expected[matches[0]], rtol=0, atol=.0001)
        ordered_reference.append(exact[matches[0]])
    assert abs(key.value - .6) < 1e-6
    if checker:
        install = root / 'pl/f_equip/pl001_0000/helm/mod'
        install.mkdir(parents=True)
        shutil.copy2(path, install / 'f_helm001_0000.mod3')
        installed = Path(shutil.copy2(shape, install / 'f_helm001_0000.mhwishape'))
        subprocess.run([str(checker), str(root), str(installed)], check=True)
        verify_offsets(root, installed, 0, ordered_reference)
    obj.shape_key_remove(key)
    assert run(path) == {'FINISHED'} and not blocks(shape)
    assert file_hashes(work) == {**other, path.name: sha256(path.read_bytes()).digest(), shape.name: sha256(shape.read_bytes()).digest()}
    assert rig.pose.bones['MhBone_000'].location.x == 4
    print('PASS: triangulation, bind pose, Smooth, masked key, arbitrary directory, isolated last-key cleanup')


def check_selection(root):
    bpy.ops.scene.new(type='EMPTY')
    col = collection('selection.mod3', bpy.context.scene.collection)
    col['~TYPE'] = 'MHW_MOD3_COLLECTION'
    bpy.context.scene.mhw_mod3_toolpanel.exportMod3Collection = col
    objects = []
    for index in range(2):
        obj = mesh_obj(f'Group_0_Sub_{index}__part', col, [(0,0,0),(1,0,0),(0,1,0)], [(0,1,2)])
        obj.shape_key_add(name='基准')
        for name, distance in [('张口', .125), ('辅助', .25)]:
            key = obj.shape_key_add(name=name, from_mix=False)
            for vertex in key.data:
                vertex.co.x += distance * (index + 1)
            key.value = .3
        preview = obj.shape_key_add(name='DUMMY_preview', from_mix=False)
        preview.data[0].co.x += 5
        preview.value = 1
        baked = obj.shape_key_add(name='DUMMY_fit' if index == 0 else 'fit', from_mix=False)
        for vertex in baked.data:
            vertex.co.x += .5
        baked.lock_shape = True
        baked.driver_add('value').driver.expression = '0.25'
        muted = obj.shape_key_add(name='muted fit', from_mix=False)
        muted.data[0].co.x += 7
        muted.value = 1
        muted.lock_shape = muted.mute = True
        objects.append(obj)

    def source_state(obj):
        keys = obj.data.shape_keys
        return (tuple(tuple(v.co) for v in obj.data.vertices),
                tuple(tuple(p.vertices) for p in obj.data.polygons), keys.reference_key.name,
                tuple((k.name, k.value, k.mute, k.lock_shape, k.relative_key.name, tuple(tuple(v.co) for v in k.data))
                      for k in keys.key_blocks))

    bpy.context.view_layer.update()
    sources = [source_state(obj) for obj in objects]
    directory = root / 'pl/f_equip/pl008_0000/body/mod'
    directory.mkdir(parents=True)
    model = directory / 'f_body008_0000.mod3'
    assert run(model) == {'FINISHED'}
    shapes = sorted(directory.glob('*.mhwishape'))
    shape, = shapes
    assert shape == model.with_suffix('.mhwishape') and set(blocks(shape)) == {0,1}
    original = file_hashes(directory)
    a, b = objects
    a.data.shape_keys.key_blocks['辅助'].mute = True
    b.data.shape_keys.key_blocks['张口'].mute = True

    # Persist the choices, then exercise the real export operator on the reopened project.
    names = [obj.name for obj in objects]
    project = root / 'selection.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    bpy.ops.wm.open_mainfile(filepath=str(project))
    a, b = [bpy.data.objects[name] for name in names]
    assert run(model) == {'FINISHED'}
    assert file_hashes(directory)[model.name] == original[model.name]
    raw = model.read_bytes()
    table, vb = struct.unpack_from('<2Q', raw, 72)
    for ordinal, name, dx in zip((0,1), ('张口', '辅助'), (12.5, 50)):
        rows = blocks(shape)[ordinal]
        record = table + 80 * int(rows[0].split()[2])
        sub, offset, _, _, _, before = struct.unpack_from('<6I', raw, record + 16)
        stride = raw[record + 14]
        x = np.ndarray((3,), '<f4', raw, vb + offset + stride * (sub + before), (stride,))
        np.testing.assert_allclose(np.sort(x), [12.5, 12.5, 112.5], rtol=0, atol=1e-5)
        assert rows[0].split()[-1] == '1' and rows[1] == f'"{name}" indexed'
        assert rows[-1] == 'end'
        offsets = np.array([row.split() for row in rows[2:-1]], dtype=np.float32)
        np.testing.assert_array_equal(offsets[:, 0], [0, 1, 2])
        np.testing.assert_allclose(offsets[:, 1:], [(dx, 0, 0)] * 3, rtol=0, atol=1e-5)
        verify_offsets(root, shape, ordinal, offsets[:, 1:])
    if checker:
        subprocess.run([str(checker), str(root), *map(str, shapes)], check=True)

    previous = file_hashes(directory)
    a.data.shape_keys.key_blocks['张口'].relative_key = a.data.shape_keys.key_blocks['辅助']
    try:
        run(model)
    except RuntimeError as error:
        assert 'not relative to Basis' in str(error)
    else:
        raise AssertionError("invalid selected key was accepted")
    a.data.shape_keys.key_blocks['张口'].relative_key = a.data.shape_keys.reference_key
    assert file_hashes(directory) == previous
    a.data.shape_keys.key_blocks['张口'].mute = True
    assert run(model) == {'FINISHED'}
    assert set(blocks(shape)) == {1} and blocks(shape)[1][1] == '"辅助" indexed'
    assert file_hashes(directory)[model.name] == original[model.name]

    def cold_status(ordinal):
        reply = subprocess.check_output([str(checker),str(root),'--mesh',
                                         model.relative_to(root).as_posix(),str(ordinal)],encoding='utf-8')
        return reply.split()[0]

    if checker:
        assert [cold_status(i) for i in (0,1)] == ['unconfigured','loaded']
    b.data.shape_keys.key_blocks['辅助'].mute = True
    assert run(model) == {'FINISHED'}
    assert not blocks(shape) and file_hashes(directory)[model.name] == original[model.name]
    if checker:
        assert [cold_status(i) for i in (0,1)] == ['unconfigured','unconfigured']
    for obj in (a, b):
        for name in ('张口', '辅助'):
            obj.data.shape_keys.key_blocks[name].mute = False
    assert run(model) == {'FINISHED'} and file_hashes(directory) == original
    if checker:
        assert [cold_status(i) for i in (0,1)] == ['loaded','loaded']
    assert [source_state(a), source_state(b)] == sources
    print('PASS: native mute/lock, driven bake, DUMMY_ precedence, baked MOD3 basis, '
          'V4 deltas, saved states, zero-channel cleanup and source preservation')


def check_collection_ownership(root):
    bpy.ops.scene.new(type='EMPTY')
    scene = bpy.context.scene
    col = collection('Shared equipment', scene.collection)
    col['~TYPE'] = 'MHW_MOD3_COLLECTION'
    scene.mhw_mod3_toolpanel.exportMod3Collection = col
    mesh = mesh_obj('Group_0_Sub_0__hat', col, [(0,0,0),(1,0,0),(0,1,0)], [(0,1,2)])
    mesh.shape_key_add(name='Basis')
    mesh.shape_key_add(name='hat', from_mix=False).data[0].co.x = 1
    work = root / 'shared workspace'
    path = work / 'hat.mod3'
    assert run(path) == {'FINISHED'}
    original = file_hashes(work)

    bpy.ops.scene.new(type='FULL_COPY')
    assert bpy.context.scene.mhw_mod3_toolpanel.exportMod3Collection != col
    try:
        run(path)
    except RuntimeError as error:
        assert str(path.with_suffix('.mhwishape')) in str(error)
    else:
        raise AssertionError('foreign owner overwritten')
    legacy = work / 'legacy.mhwishape'
    legacy.write_bytes(b'MHWI_EQUIPMENT_V3 0 0')
    try:
        run(legacy.with_suffix('.mod3'))
    except RuntimeError as error:
        assert str(legacy) in str(error)
    else:
        raise AssertionError('legacy file overwritten')
    assert legacy.read_bytes() == b'MHWI_EQUIPMENT_V3 0 0' and not legacy.with_suffix('.mod3').exists()
    legacy.unlink()
    assert run(work / 'copy.mod3') == {'FINISHED'}
    assert len(list(work.glob('*.mhwishape'))) == 2
    assert all(file_hashes(work)[name] == value for name, value in original.items())

    survivor = bpy.context.scene
    survivor.collection.children.link(col)
    survivor.mhw_mod3_toolpanel.exportMod3Collection = col
    bpy.data.scenes.remove(scene)
    project = root / 'collection-ownership.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    bpy.ops.wm.open_mainfile(filepath=str(project))
    col = bpy.context.scene.mhw_mod3_toolpanel.exportMod3Collection
    mesh, = col.objects
    mesh.shape_key_remove(mesh.data.shape_keys.key_blocks['hat'])
    assert run(path) == {'FINISHED'}
    own_shape, = [name for name in original if name.endswith('.mhwishape')]
    assert not blocks(work / own_shape) and len(list(work.glob('*.mhwishape'))) == 2
    print('PASS: separate files after full scene copy; ownership survives scene deletion and reopening the project')


if __name__ == '__main__':
    package = importlib.import_module(checkout.name)
    # The updater normally writes a status file into the checkout on registration.
    with patch.object(package.addon_updater_ops, 'register'), patch.object(package.addon_updater_ops, 'unregister'):
        addon = addon_utils.enable(checkout.name, default_set=True)
        assert addon and Path(addon.__file__).resolve().parent == checkout
        bpy.context.preferences.addons[checkout.name].preferences.showConsole = False
        try:
            with TemporaryDirectory() as directory:
                main(Path(directory))
                check_deformed_quad(Path(directory))
                check_collection_ownership(Path(directory))
                # The MOD3 writer stamps the current second into the header.
                writer = importlib.import_module(f'{checkout.name}.addons.MHW_Model_Editor.modules.mod3.file_mod3')
                with patch.object(writer, 'time') as clock:
                    clock.time.return_value = 1600000000
                    check_selection(Path(directory))
        finally:
            addon_utils.disable(checkout.name, default_set=True)
