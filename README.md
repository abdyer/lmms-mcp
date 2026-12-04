# lmms-mcp

An MCP server that lets an MCP client (for example Claude Code) control a running
[LMMS](https://lmms.io) through the LMMS local control socket.

**Status: work in progress.** The control socket is not in LMMS yet. It is proposed in a
pull request to LMMS/lmms. This repo now has the connection layer only; the tools come
next.

## How it connects

1. Start LMMS with `--control-socket` (or turn the control socket on in Settings).
2. LMMS writes a connection file, `<name>.json`, in a per-user runtime folder:
   - macOS: `$TMPDIR/lmms/`
   - Linux: `$XDG_RUNTIME_DIR/lmms/` (or `$TMPDIR` or `/tmp`, then `lmms-<uid>/`)
   - Windows: `%LOCALAPPDATA%\LMMS\run\`
3. The bridge reads that file to get the socket address and the token. The default
   name is `control`. If LMMS uses `--control-socket=<name>`, set `LMMS_CONTROL=<name>`
   for the bridge.

The bridge connects on the first tool call, not at start-up, so you can start LMMS
before or after the MCP client. After LMMS restarts, the next call connects again.

## Run it

```bash
uvx --from git+https://github.com/abdyer/lmms-mcp lmms-mcp
```

Add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user lmms -- uvx --from git+https://github.com/abdyer/lmms-mcp lmms-mcp
```

## Develop

```bash
uv run pytest
```

The tests use a fake LMMS server. They do not need LMMS.

**Windows:** tested against a fake named pipe server only.

## License

MIT
