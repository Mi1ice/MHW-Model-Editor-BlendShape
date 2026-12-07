# MHW Model Editor – BlendShape

这是一个用于制作《怪物猎人：世界 / 冰原》装备模型的 Blender 插件。你可以在同一个工程里编辑装备、为各个网格选择形态键，然后一次导出模型和形态键文件。游戏内的形变由配套的 [MHWI-BlendShape 运行时](https://github.com/Mi1ice/MHWI-BlendShape) 加载。

本项目基于诸葛不太亮（chikichikibangbang）和 NSACloud 的 MHW Model Editor v0.12，保留了 MOD3 模型、MRL3 材质、CTC 物理链和 CCL 碰撞体的导入导出功能。常规模型编辑可参考[上游使用指南](https://github.com/chikichikibangbang/MHW_Model_Editor/wiki)。

**AI 辅助声明**　本 fork 由 Mi1ice 维护。OpenAI 的 AI 编程助手 Codex 参与了本 fork 的开发和文档编写。

## 安装

使用 Blender 5.1.2 和本分支的 **0.12.1** 插件 ZIP。打开 **编辑 → 偏好设置 → 插件**，在右上角菜单选择 **从磁盘安装（Install from Disk）**，选中 ZIP。安装后，确认插件列表中的 **MHW Model Editor - BlendShape** 已启用。

## 第一次导出带形态键的装备

1. **准备模型。** 打开已有的装备工程，或通过 **文件 → 导入 → MHW Model Editor → MHW MOD3** 导入装备。在需要形变的 LOD 0（最高细节级别）网格上创建形态键。每个要导出的键都必须直接相对于 `Basis`。
2. **选择要发布的键。** 选中带形态键的网格，在 **网格数据属性**（绿色三角图标）中打开 **装备形态键导出选择 / Equipment Shape Keys for Export**。默认包含全部非 `Basis` 键，点击键名前的复选框可以排除草稿键。每个对象独立选择，面板顶部显示对象名和已选数量。
3. **联合导出。** 打开 **文件 → 导出 → MHW Model Editor → MHW MOD3**，选择目标装备集合，勾选 **同时导出装备形态键 / Export Equipment Shape Keys**。首次导出可选空目录。成功后保存 `.blend`，保留集合的导出身份，供下次覆盖同名形态键文件时使用。
4. **成对安装。** 将同次导出的两个文件一起放进该装备对应的模型目录。例如，头部模型 `f_helm004_0000.mod3` 会配有 `f_helm004_0000.mhwishape`。形态键文件使用 V4 格式，一份文件包含该模型所有选中的 LOD 0 子网格及其键。游戏端安装方法见[运行时说明](https://github.com/Mi1ice/MHWI-BlendShape#readme)。

## 修改后再次导出

- **新增或改名的键。** 手动勾选的清单按键名保存在工程里。新增或改名后，重新核对该对象的清单。点击 **全选** 可恢复自动包含今后新增键的行为。
- **调整过网格。** 联合导出会按本次 MOD3 的最终顶点重新匹配形态键，包括导出时因 UV 缝或锐边产生的拆点。修改网格或调整子网格顺序后，请重新联合导出并替换两个文件。
- **移除已发布的键。** 取消一个网格的全部键，该网格就会从形态键文件中省略。如果整个模型都清空，保持联合导出开启，并用新生成的零块 `.mhwishape` 替换旧文件。关闭联合导出只写 MOD3，旧形态键文件会继续留在目录里。

## 常见问题

**需要把滑块都归零吗？** 导出器在临时副本上采样，工程里的滑块可以留在当前预览位置。每个键记录的是蒙皮前从 `Basis` 到单键权重 1 的顶点位移。运行时按权重线性叠加这些位移，非线性修改器在中间权重下的效果可能与 Blender 预览有差异。

**导出提示无法验证修改器，应该检查哪里？** 查看报错中列出的对象和修改器。对于参与形态键导出的网格，插件支持通过顶点对应检查的 **Lattice、Simple Deform 和 Smooth**。Mirror、Subdivision Surface 等启用的修改器会阻止联合导出。

## 项目与反馈

形态键选择或联合导出遇到问题，可通过取得测试包的渠道向 Mi1ice 反馈。请附 Blender 和插件版本、出错的操作步骤，以及窗口或系统控制台中的完整报错。

本分支沿用 [GPL-3.0-or-later 许可证](LICENSE.GPL)。上游的版本记录和完整贡献者名单见[原项目](https://github.com/chikichikibangbang/MHW_Model_Editor)。
