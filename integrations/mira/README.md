# 在 Mira 查看 MessageHub 待办概览

从 Mira 右侧栏的「应用」打开 MessageHub。窄面板和展开窗格共用同一个页面，并跟随宿主明暗主题。「刷新」重新读取最近一次导出，面板重新可见时也会读取一次。对话里选中 MessageHub 后，可查询同一份概览。

## 数据范围

导出器以只读模式打开指定 SQLite 库，用一次聚合查询统计待处理（待办、已接受、进行中）、待确认和已完成。快照包含三个数字、导出时间、格式版本和测试数据标记。本机 MessageHub 保持为待办编辑和消息回查入口。

Space App 页面通过 `space.fn` 调用宿主函数，函数使用 `files:read` 读取指定目录中的 `summary.json`。目标目录只存放这份概览。同步为单向快照，先运行导出，再在侧栏刷新。Mira 页面运行在无网络沙箱中。

## 接入本机

1. 在本机 Mira 用 `mirasim-publish app new` 创建草稿。以 CLI 回显的实际工作区为准。
2. 将 [示例清单](publish.example.json) 中的应用字段合并到新建的条目。将 `ui.root` 与 `functions.entry` 调整为以该工作区为基准的相对路径。示例使用名为 `MessageHub-mira` 的同级检出。创建专用目录 `apps/messagehub-data`。
3. 用 `mirasim-publish app check messagehub` 验证，打开侧栏草稿。示例的发布对象为管理员。
4. 要连接真实待办时，显式指定数据库及快照路径。以下是本机路径示例。

   ```powershell
   python scripts/export_mira_summary.py --db D:\Projects\MessageHub\runtime\messagehub.db --output D:\Projects\apps\messagehub-data\summary.json
   ```

   合成库测试时给导出命令加 `--sample`，页面会标明「测试数据」。需要给其他人开放时，由空间管理员确认权限与可见范围后提交。
