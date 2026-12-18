# CodeGraph MCP

Download the wheel from the [development preview](https://github.com/fourwich/codegraph/releases/tag/preview-0.4.0.dev1). Install it with the MCP extra, then index the repository.

```bash
python -m pip install "./codegraphx-0.4.0.dev1-py3-none-any.whl[mcp]"
codegraph index /path/to/repo
```

Configure a stdio server in a client that supports MCP. Use the absolute path
to your indexed repository.

```toml
[mcp_servers.codegraph]
command = "codegraph-mcp"
args = ["--root", "/path/to/repo"]
```

| Tool | Inputs | Result |
|---|---|---|
| `why` | `location`, optional `include_events` | Direct evidence and related context for a line or unique symbol |
| `list_decisions` | Optional `scope` and `limit` | Recent recorded design decisions for a file or directory |
| `snapshot` | `at` as a local YYYY-MM-DD date, optional `scope` | Node, edge, and decision counts plus sample symbols |

The server reads the selected repository's local index. Run `codegraph index`
again after new commits to refresh the data.
