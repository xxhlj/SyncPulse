# Contributing to SyncPulse

欢迎参与 SyncPulse 开源项目！为了让项目长期可维护、上下文清晰，请遵循以下约定。

## 开发环境

1. 安装 [`uv`](https://docs.astral.sh/uv/)（本机已安装时跳过）。
2. 在项目根目录执行：
   ```powershell
   uv sync
   ```
3. 运行应用：
   ```powershell
   uv run syncpulse
   ```

## 提交前检查

每次修改后请确保以下命令全部通过：

```powershell
uv run ruff check src tests
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -v
uv run python -m syncpulse --self-check
```

## 代码与文档规范

- 遵守 [AGENTS.md](AGENTS.md) 中的架构边界（`core/` 与 `lan/` 严禁导入 `PySide6`）。
- 新配置或持久化字段必须兼容 `schema_version`，避免破坏老版本用户数据。
- 若新增/修改模块、局域网接口、同步策略或架构约束，请同步更新：
  - `AGENTS.md`（若模块职责或“去哪里改”映射变化）
  - `docs/ARCHITECTURE.md` / `docs/PROTOCOL.md` / `docs/DECISIONS.md`（若对应设计变化）
  - `CHANGELOG.md`（在 `[Unreleased]` 或新版本下记录）
- 所有源码与文档使用 UTF-8 编码，保持对中文路径和文件名的完整兼容。

## PR 建议

- 一个 PR 聚焦一个清晰的功能或修复，附带对应的自动化测试。
- 避免将运行时数据（`tasks.json`、`settings.json`、`.syncpulse_backup`）提交到仓库。
