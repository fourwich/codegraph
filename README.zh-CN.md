# CodeGraph

<p align="right">
  <a href="README.md">English</a> · <b>简体中文</b>
</p>

[![PyPI](https://img.shields.io/pypi/v/codegraphx)](https://pypi.org/project/codegraphx/)
[![CI](https://github.com/fourwich/codegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/fourwich/codegraph/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**查一行代码为什么这样写。** 给 CodeGraph 一个文件和行号，或者一个符号名。它会从 Git 提交说明、架构决策记录（ADR）和变更日志中寻找已记录的理由，并告诉你去哪里看原文。索引保存在本机的 SQLite 数据库里。

[看 60 秒演示](https://fourwich.github.io/codegraph/demo.html) · [阅读使用文档](https://fourwich.github.io/codegraph/docs/) · [下载 CodeGraph 0.4.0](https://github.com/fourwich/codegraph/releases/tag/v0.4.0)

## 快速开始

需要 Python 3.10+ 和 Git。下面的命令会从 PyPI 安装稳定版。包名叫 `codegraphx`，安装后用 `codegraph` 命令。

```bash
python -m pip install codegraphx
```

在你自己的仓库里建立索引，把 `src/app.py:42` 换成想了解的代码位置。

```bash
codegraph index .
codegraph why src/app.py:42
```

基础命令在本机运行，无需配置 API 密钥。索引保存在仓库内的 `.codegraph/graph.db`。如果仓库很少记录设计理由，能查到的结果也会少一些。

### 试一次有答案的查询

下面的命令从 GitHub 安装 CodeGraph 0.4.0，为项目自身建立索引，并查询存储代码为什么使用 SQLite。

```bash
python -m pip install https://github.com/fourwich/codegraph/releases/download/v0.4.0/codegraphx-0.4.0-py3-none-any.whl
git clone --depth 1 --branch v0.4.0 https://github.com/fourwich/codegraph.git
cd codegraph
codegraph index .
codegraph why insert_nodes --explain
```

结果应包含 **ADR-001**。这条记录选择 SQLite，让开发者无需运行数据库服务就能使用项目。记录里明确指出了这项决定适用的文件。[查看 ADR-001 原文](docs/adr/001-use-sqlite-default.md)

<details>
<summary>查看真实的终端输出</summary>

![查询 insert_nodes 的真实输出](docs/assets/why.svg)

[建立索引](docs/assets/index.svg) · [查看决策时间线](docs/assets/decisions.svg) · [查看冲突报告](docs/assets/conflicts.svg)

</details>

## 如何读结果

CodeGraph 会说明结果是怎么找到的。与当前符号关联的决策会作为直接依据，文件、提交或目录范围内的记录会列为相关背景。普通改动归在历史记录里，可通过 `--include-events` 查看。索引里查不到相应理由时，`why` 会明确提示。

如果你维护自己的 ADR，可以在 Markdown 文件里注明这项决定适用于哪段代码，之后便能从相关代码查询这条设计记录。

```markdown
<!-- governs: src/codegraph/storage.py -->
```

在公开的 Express.js 案例中，CodeGraph 将已索引的 242 条记录中的 22 条识别为决策。能查到多少理由，取决于项目是否有记录设计原因的习惯，以及这些记录能否指向具体代码。[Express.js 案例](docs/case-study.md) · [抽取方法与局限](docs/extraction-recall.md)

## 命令速查

下面的路径和日期可换成你自己的。运行 `codegraph --help` 可查看全部 9 个命令行命令及参数。

| 命令 | 用途 |
|---|---|
| `codegraph index . --depth 100` | 建立或刷新本地索引 |
| `codegraph why src/app.py:42 --json` | 查询指定代码行并输出 JSON |
| `codegraph graph --at 2026-09-23 --scope src` | 查看本地日历上指定日期的代码结构 |
| `codegraph decisions --timeline` | 按时间顺序浏览决策 |
| `codegraph diff 2026-09-23 2026-09-24` | 比较两个 Git 引用或日期之间的决策记录 |
| `codegraph conflicts --scope src` | 查看可能有冲突的决策 |
| `codegraph export --for-ai --scope src` | 导出给编程助手使用的 Markdown 上下文 |
| `codegraph serve` | 安装 `serve` 扩展依赖后打开本地图谱 |
| `codegraph install-skills --list` | 查看支持的技能安装目标 |

可以直接按 `insert_nodes` 这样的符号名查询。在仓库外查询时，加上 `--root /path/to/repo` 指定已建立索引的仓库。设置 `CODEGRAPH_LANG=zh` 可启用中文命令行输出。[JSON 输出契约](docs/json-contract.md)

## 编辑器、助手与本地图谱

| 集成 | 怎样使用 |
|---|---|
| **本地图谱** | 安装 `codegraphx[serve]`，在仓库内运行 `codegraph serve`。0.4.0 自带网页所需资源，断网也可以打开图谱。 |
| **VS Code** | 从[0.4.0 发布页](https://github.com/fourwich/codegraph/releases/tag/v0.4.0)下载 VSIX，在扩展面板中选择「从 VSIX 安装」，并将0.4.0 CLI 加入 PATH。在代码行上选择 **CodeGraph: Show decision** 即可查询。 |
| **DeepSeek Harness** | 安装 DSH 插件后可以直接在编程会话里提问，也可以点代码块上的「为什么这样写？」。首次查询会自动准备索引。[DSH 插件指南](dsh-plugin/README.md) |
| **MCP** | 安装带 MCP 支持的 CodeGraph，再把 `codegraph-mcp --root /path/to/repo` 配置为 stdio 服务。[MCP 配置指南](docs-site/integrations/mcp.md) |
| **编程助手技能** | 运行 `codegraph install-skills`，或使用 `npx skills add fourwich/codegraph`。技能会告诉助手何时查索引，以及怎样解读查询结果。[技能源码](skills/codegraph-why/) |
| **Ollama** | 安装 `codegraphx[llm]`，启动本地 Ollama 后运行 `codegraph index . --use-llm`，按需启用模型辅助抽取。 |

## 支持的语言

| 语言 | 文件扩展名 |
|---|---|
| TypeScript | `.ts`、`.tsx` |
| JavaScript | `.js`、`.mjs`、`.cjs` |
| Python | `.py` |
| Java | `.java` |
| Go | `.go` |
| Rust | `.rs` |
| C++ | `.cpp`、`.cc`、`.cxx`、`.hpp`、`.hh`、`.hxx`、`.h` |

CodeGraph 仍处于早期阶段，支持 7 种语言。CodeGraph 沿 Git 的第一父提交历史索引已提交的源码，并读取本地 ADR 和变更日志。[架构说明](docs/architecture.md) · [性能基准](docs/benchmarks.md) · [项目的架构决策](docs/adr/)

## 开发与贡献

克隆仓库后，安装所有可选功能的依赖，再运行完整测试。

```bash
python -m pip install -e ".[dev,serve,llm,mcp]"
python -m pytest -q
```

完整测试包含 358 个测试，覆盖率 80% 以上。欢迎提交问题、案例和代码改进。[贡献指南](CONTRIBUTING.md)

早期参赛提交保留在存档中。更新后的测量数据以仓库的性能基准文档为准。[Devpost 存档](docs/devpost_edit_kit.md)

用 AI 编程助手做 API 查找、调试和文档。架构、设计决策和最终代码审查是我自己的。

[MIT 许可证](LICENSE)
