# WillFate Local Web Workbench (`web-ui` Optional Branch)

本目录是 WillFate `web-ui` 可选分支提供的本地单机网页工作台（标准库 HTTP 服务 + 零构建单页前端），提供：
- 对话与异步排盘解读任务视图
- 只读图谱记忆节点与关系可视化浏览（`/archive`）
- 本地心情日记（Journal）、随手笔记（Notes）与历史解读归档列表

> 若你只需在 Claude Code / Codex / Antigravity / WorkBuddy / Cursor / DSH 中通过对话使用排盘与长期记忆，使用默认 `main` 分支即可，无需运行本服务。

## 启动方式

在仓库根目录下先完成核心初始化（`python willfate_cli.py init --install-runtime`），然后启动本地网页服务：

```bash
python bridge/server.py --host 127.0.0.1 --port 8765
```

- 默认仅绑定本机回环地址 `[http://127.0.0.1:8765](http://127.0.0.1:8765)`；
- 首次启动若未设置环境变量 `MINGLI_PRIMARY_USER_PASSWORD`，服务会自动在 `bridge/data/auth/initial-passwords.local.json`（已被 `.gitignore` 忽略，永不入库）中生成随机本地登录口令。你也可以复制 `bridge/.env.example` 为 `bridge/.env` 自行设置固定口令。

## 自检与测试

```bash
python bridge/server.py --self-test
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest bridge/tests -q
```
