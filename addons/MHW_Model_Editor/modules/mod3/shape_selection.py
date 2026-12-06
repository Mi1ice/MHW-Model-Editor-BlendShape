"""Per-object selection for the joint MOD3 and equipment shape export."""
import bpy


class MHW_ShapeKeyName(bpy.types.PropertyGroup):
    # Collection entries use Blender's built-in name field.
    pass


class MHW_ShapeExportSelection(bpy.types.PropertyGroup):
    explicit: bpy.props.BoolProperty(default=False)
    names: bpy.props.CollectionProperty(type=MHW_ShapeKeyName)
    list_index: bpy.props.IntProperty(default=1, options={'SKIP_SAVE'})


def export_key_names(obj):
    """Return selected non-Basis names in Blender order, including for older projects."""
    keys = obj.data.shape_keys
    if not keys:
        return []
    selection = obj.mhwi_shape_export
    names = [key.name for key in keys.key_blocks if key != keys.reference_key]
    if not selection.explicit:
        return names
    allowed = {entry.name for entry in selection.names}
    return [name for name in names if name in allowed]


class MHW_MOD3_OT_choose_export_keys(bpy.types.Operator):
    bl_idname = "mhw_mod3.choose_export_keys"
    bl_label = "Choose Equipment Shape Keys"
    bl_options = {'UNDO'}

    action: bpy.props.EnumProperty(items=[
        ('TOGGLE', "Toggle", ""), ('ALL', "Select All", ""), ('NONE', "Deselect All", "")])
    key_name: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj and obj.type == 'MESH' and obj.data.shape_keys is not None

    def execute(self, context):
        obj = context.object
        selection = obj.mhwi_shape_export
        if self.action == 'TOGGLE':
            keys = obj.data.shape_keys
            key = keys.key_blocks.get(self.key_name)
            if key is None or key == keys.reference_key:
                return {'CANCELLED'}
            if not selection.explicit:
                for name in export_key_names(obj):
                    selection.names.add().name = name
                selection.explicit = True
            index = selection.names.find(key.name)
            if index < 0:
                selection.names.add().name = key.name
            else:
                selection.names.remove(index)
        else:
            selection.names.clear()
            selection.explicit = self.action == 'NONE'
        return {'FINISHED'}


class MHW_UL_export_shape_keys(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        return [self.bitflag_filter_item if key != data.reference_key else 0
                for key in data.key_blocks], []

    def draw_filter(self, context, layout):
        pass

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        selected = not active_data.explicit or item.name in active_data.names
        op = layout.operator(MHW_MOD3_OT_choose_export_keys.bl_idname, text=item.name,
                             translate=False, emboss=False,
                             icon='CHECKBOX_HLT' if selected else 'CHECKBOX_DEHLT')
        op.action = 'TOGGLE'
        op.key_name = item.name


class DATA_PT_mhwi_export_shape_keys(bpy.types.Panel):
    bl_label = "Equipment Shape Keys for Export"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.type == 'MESH' and obj.data == context.mesh and obj.data.shape_keys is not None

    def draw(self, context):
        obj = context.object
        keys = obj.data.shape_keys
        self.layout.label(text=f"{obj.name}   {len(export_key_names(obj))} / {len(keys.key_blocks) - 1}",
                          translate=False, icon='OBJECT_DATA')
        row = self.layout.row(align=True)
        row.operator(MHW_MOD3_OT_choose_export_keys.bl_idname, text="Select All").action = 'ALL'
        row.operator(MHW_MOD3_OT_choose_export_keys.bl_idname, text="Deselect All").action = 'NONE'
        self.layout.template_list("MHW_UL_export_shape_keys", "", keys, "key_blocks",
                                  obj.mhwi_shape_export, "list_index", rows=6)


def register():
    bpy.types.Object.mhwi_shape_export = bpy.props.PointerProperty(type=MHW_ShapeExportSelection)


def unregister():
    del bpy.types.Object.mhwi_shape_export
