# CodeGraph for DeepSeek Harness

[简体中文](#简体中文)

Find the decisions recorded behind code in the current project. CodeGraph uses Git
history, architecture decision records and changelogs to show the reason and its source.

## Install

Use DeepSeek Harness 0.3.0-rc.3 or a later 0.3 release. Open **Plugin Manager** and
install the bundle using its absolute path or download URL. [Download dsh-codegraph-1.3.0.tgz](https://github.com/fourwich/codegraph/releases/download/dsh-v1.3.0/dsh-codegraph-1.3.0.tgz)
For a source checkout, install the dependencies in `dsh-plugin` with
`pnpm install --frozen-lockfile`, then install the directory in Plugin Manager.

The first query uses an existing CodeGraph 0.4+ CLI if available. Otherwise DSH asks
to install CodeGraph 0.4.0 and its dependencies in the plugin's own Python
environment. The installer uses the Python bundled with DSH when available and
downloads the checked wheel from GitHub. The installation needs a network connection.
Once installed, indexing and queries run locally. For manual installation, download
the wheel from the [CodeGraph 0.4.0 release](https://github.com/fourwich/codegraph/releases/tag/v0.4.0)
and set `cliPath` if the executable is outside PATH.

## Ask about a decision

Open a coding session in your project or one of its subdirectories. Ask
“Why does `src/codegraph/storage.py:239` use SQLite?” or ask about a function by name.
CodeGraph builds the index automatically, and the DSH job shows progress and can
be cancelled from the session. The index starts with 50 commits. If Git HEAD moves,
the next query updates it. Git history should contain the saved source changes before
a query about an edited line can use them.

Click **Why?** on a completed code block to add a question to the same session's
draft. Review it and send it when ready. If the draft is unavailable, the button
copies the question so you can paste it.

A result shows direct evidence, related context, or that no rationale was found in
the index. Select a listed location if multiple definitions share a name. Ask for
more records to see beyond the default three.

## Settings

| Key | Default | Purpose |
|---|---|---|
| `cliPath` | `codegraph` | Executable name or absolute path of a compatible CLI. |
| `autoIndex` | `true` | Build or refresh the index when a query needs it. |
| `timeoutMs` | `120000` | Time limit for one index or query command, in milliseconds. |
| `language` | `auto` | Fallback for tool cards and diagnostics. Choose `zh` or `en` to set it. |

`codegraph_why` uses an exact symbol or `path:line`. `codegraph_index` and
`codegraph_status` allow you to refresh the index or inspect the CLI and project
without supplying a path. The DSH preset needs access to the CodeGraph tools.

## 简体中文

在 DeepSeek Harness 的编程会话里查询一段代码的设计原因。CodeGraph 会从 Git 历史、架构决策记录和变更日志里寻找依据。

### 安装

需要 DeepSeek Harness 0.3.0-rc.3 或更新的 0.3 版本。打开 **插件管理**，使用安装包的绝对路径或下载地址安装。使用源码时，在 `dsh-plugin` 目录运行 `pnpm install --frozen-lockfile`，再通过插件管理安装该目录。[下载 dsh-codegraph-1.3.0.tgz](https://github.com/fourwich/codegraph/releases/download/dsh-v1.3.0/dsh-codegraph-1.3.0.tgz)

第一次查询会先检查已有的 CodeGraph。需要安装时，DSH 会弹出确认，将 CodeGraph 0.4.0 和依赖装进插件专用的 Python 环境。首次安装需要联网，以后建索引和查询都在本地完成。也可以手动下载 wheel，再在插件设置中填写 `cliPath`。[CodeGraph 0.4.0 发布页](https://github.com/fourwich/codegraph/releases/tag/v0.4.0)

### 使用

在项目目录或子目录打开编程会话，直接问「`src/codegraph/storage.py:239` 为什么用 SQLite？」也可以只给出函数名。第一次查询会自动索引最近 50 次提交，可在 DSH 任务里查看进度或取消。Git 有新提交后，下次查询会更新索引。修改已索引的 Git 源码后，保存并提交再查。

点击聊天代码块上的 **为什么这样写？**，问题会加入当前输入框，保留已有草稿和附件。确认内容后再发送。输入框不可用时，按钮会复制问题。

结果会标出直接依据、相关背景或暂无记录，并保留来源。有同名函数时，可选用候选列表里的文件和行号。默认显示三条记录，也可以继续问更多。

### 常用设置

- `cliPath` 指定已有的 CodeGraph 0.4 或更新的 0.x 版本。
- `autoIndex` 默认开启，可关闭后手动让助手为项目建立或更新索引。
- `timeoutMs` 默认 `120000` 毫秒，适用于单次索引或查询。
- `language` 默认为 `auto`，也可以设为 `zh` 或 `en`。

### 验证

运行 `node dsh-plugin/test-client.mjs` 检查中英文按钮和草稿操作。宿主测试使用 DSH 随附的 Electron，并设置 `ELECTRON_RUN_AS_NODE=1`、`DSH_INSTALL_DIR` 和 `CODEGRAPH_CLI` 后运行 `dsh-plugin/test-host.mjs`。加上 `CODEGRAPH_TEST_INSTALL=1` 会在临时 DSH 目录联网验证首次安装。
