from .addons.MHW_Model_Editor import register as addon_register, unregister as addon_unregister
from . import addon_updater_ops

bl_info = {
    "name": 'MHW Model Editor - BlendShape',
    "author": '诸葛不太亮, NSACloud',
    "blender": (2, 93, 0),
    "version": (0, 12, 2),
    "description": 'Import, edit and export MHW models with MHWI BlendShape support',
    "warning": '',
    "wiki_url": 'https://github.com/Mi1ice/MHW-Model-Editor-BlendShape#readme',
    "tracker_url": '',
    "category": 'Import-Export'
}

# The extension loader removes the public bl_info before calling register().
_updater_info = bl_info

def register():
    addon_updater_ops.register(_updater_info)
    addon_register()

def unregister():
    addon_updater_ops.unregister()
    addon_unregister()

    