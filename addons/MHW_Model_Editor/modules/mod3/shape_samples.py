"""Sample relative shape keys on private meshes and track the UV/sharp-edge splits."""
import bpy
import numpy as np


class ShapeExportError(ValueError):
    pass


def coordinates(mesh):
    values = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", values)
    return values.reshape(-1, 3)


def integers(items, field):
    values = np.empty(len(items), dtype=np.int32)
    items.foreach_get(field, values)
    return values


def attribute_values(mesh, name, domain):
    attr = mesh.attributes.get(name)
    if attr is None or attr.domain != domain or attr.data_type != 'INT':
        raise ShapeExportError(f"Lost {domain} vertex provenance on {mesh.name}")
    return integers(attr.data, "value")


class MeshSamples:
    def __init__(self, mesh, point_name):
        self.point_name = point_name
        self.base = coordinates(mesh)
        self.ids = np.arange(1, len(self.base) + 1, dtype=np.int32)
        self.corners = integers(mesh.loops, "vertex_index")
        self.keys = {}
        self.verify_sample(mesh)
        # A separate corner label lets us verify split point inheritance, even
        # where two disconnected source points have exactly the same position.
        attr = mesh.attributes.new("mhwi_source_corner", 'INT', 'CORNER')
        self.corner_name = attr.name
        attr.data.foreach_set("value", self.ids[self.corners])

    def verify_sample(self, mesh):
        if (not np.array_equal(attribute_values(mesh, self.point_name, 'POINT'), self.ids)
                or not np.array_equal(integers(mesh.loops, "vertex_index"), self.corners)):
            raise ShapeExportError("Modifier changed vertex identity or face corners")

    def split_sources(self, mesh):
        ids = attribute_values(mesh, self.point_name, 'POINT')
        corners = integers(mesh.loops, "vertex_index")
        if (not np.array_equal(np.unique(ids), self.ids)
                or not np.array_equal(ids[corners], attribute_values(mesh, self.corner_name, 'CORNER'))
                or not np.array_equal(coordinates(mesh), self.base[ids - 1])):
            raise ShapeExportError("Split or triangulated geometry lost its source vertex identity")
        return ids - 1


class ExportScene:
    """Own all temporary geometry for a joint export, including failed samples."""
    def __enter__(self):
        self.active = bpy.context.view_layer.objects.active
        self.mode = self.active.mode if self.active else 'OBJECT'
        self.selected = list(bpy.context.selected_objects)
        self.collection = bpy.data.collections.new("MHWI export work")
        bpy.context.scene.collection.children.link(self.collection)
        self.meshes = []
        self.armature = None
        self.records = {}
        self.channel_count = 0
        self.baked_count = 0
        return self

    def __exit__(self, *exc):
        active = bpy.context.view_layer.objects.active
        if active and active.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj in list(self.collection.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(self.collection)
        for mesh in self.meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        if self.armature is not None:
            bpy.data.armatures.remove(self.armature)
        for obj in bpy.context.selected_objects:
            obj.select_set(False)
        for obj in self.selected:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = self.active
        if self.active and self.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=self.mode)

    def copy_mesh(self, obj):
        source = obj.copy()
        source.data = obj.data.copy()
        self.meshes.append(source.data)
        self.collection.objects.link(source)
        return source

    def clone(self, obj, dg, lod0):
        ancestor = obj
        while ancestor.parent:
            if ancestor.parent_type == 'BONE':
                raise ShapeExportError(f"Cannot verify the bind transform of bone-parented object '{ancestor.name}'")
            ancestor = ancestor.parent
        source = self.copy_mesh(obj)
        # Hidden meshes can be included when "Only Visible Meshes" is off.
        # The dependency graph must evaluate the private object for every key.
        source.hide_viewport = False
        source.hide_set(False)
        keys = source.data.shape_keys
        exported = []
        if keys:
            if keys == obj.data.shape_keys:
                raise ShapeExportError("Could not isolate shape key data")
            if not keys.use_relative:
                raise ShapeExportError("Absolute shape keys are unsupported")
            # Freeze driven/animated states at this frame before sampling individual channels.
            dg.update()
            states = {key.name: (key.mute, getattr(key, "lock_shape", False), key.value)
                      for key in keys.evaluated_get(dg).key_blocks}
            keys.animation_data_clear()
            source.show_only_shape_key = False
            for key in keys.key_blocks:
                if key == keys.reference_key:
                    continue
                muted, locked, value = states[key.name]
                key.mute = muted
                if muted:
                    continue
                if locked:
                    key.value = value
                    if value != 0:
                        self.baked_count += 1
                    continue
                key.slider_min = min(key.slider_min, 0)
                key.slider_max = max(key.slider_max, 1)
                key.value = 0
                if lod0 and not key.name.startswith("DUMMY_"):
                    if key.relative_key != keys.reference_key:
                        raise ShapeExportError(f"{key.name} is not relative to Basis")
                    exported.append(key)
            self.channel_count += len(exported)
        for modifier in list(source.modifiers):
            if modifier.type == 'ARMATURE':
                source.modifiers.remove(modifier)  # export before skeletal animation
            elif exported and modifier.show_viewport and modifier.type not in {'LATTICE', 'SIMPLE_DEFORM', 'SMOOTH'}:
                raise ShapeExportError(f"Cannot verify modifier '{modifier.name}' ({modifier.type})")
        if exported:
            attr = source.data.attributes.new("mhwi_source_point", 'INT', 'POINT')
            point_name = attr.name
            attr.data.foreach_set("value", np.arange(1, len(attr.data) + 1, dtype=np.int32))

        dg.update()
        basis = bpy.data.meshes.new_from_object(source.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        self.meshes.append(basis)
        samples = MeshSamples(basis, point_name) if exported else None
        for key in exported:
            key.value = 1
            dg.update()
            evaluated = source.evaluated_get(dg)
            mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=dg)
            try:
                samples.verify_sample(mesh)
                samples.keys[key.name] = coordinates(mesh).astype(np.float64) - samples.base
            finally:
                evaluated.to_mesh_clear()
            key.value = 0

        # Keep the Basis snapshot and vertex groups. Do not evaluate the
        # modifier stack a second time while running the editor's split tools.
        source.modifiers.clear()
        source.data = basis
        return source, samples
