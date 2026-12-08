# LyX MCP Server

[Chinese README](README.zh-CN.md)

LyX MCP Server lets AI assistants edit LyX papers with tracked changes, including text and selected document structures, and export PDFs. It helps you review each change clearly and keep the paper ready for PDF export throughout revision.

## Prerequisites

- **Linux** with `/proc` and `prctl(PR_SET_PDEATHSIG)`. Process cleanup and the integration tests use Linux facilities. The installed LyX/Qt build must provide the offscreen platform plugin; this server currently supports only that backend.
- **LyX 2.4.x or 2.5.x** installed locally. Set `[lyx].binary` to the absolute executable path.
- **Python 3.11 or newer**, `venv`, and `pip` to install the MCP server and dependencies.
- **A working LaTeX toolchain** for `pdf2` export, including `pdflatex`, a bibliography tool such as `bibtex` for documents that use it, and the TeX packages required by the paper. Visible revisions require `xcolor.sty` and `ulem.sty`. Documents with SVG images may also need an SVG converter such as Inkscape.
- **Writable paths.** `[lyx].runtime_root` must be writable and permit FIFOs and subprocesses. Each paper and any persistent export destination must be inside a configured `[security].allowed_roots` directory. The server user needs read access to bibliography and image assets and write access to the paper directory.

Check the base installation before configuring an MCP client:

```bash
python3 --version
lyx -version
command -v pdflatex
command -v bibtex
kpsewhich xcolor.sty
kpsewhich ulem.sty
```

A command that prints no path indicates a missing dependency needed for documents that use that feature. For an SVG-based paper, also check `command -v inkscape` or its configured converter.

## Install and connect

From this repository:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp config.example.toml config.toml
```

For Codex, install the bundled [LyX paper editing skill](skill/lyx-paper-editing/SKILL.md) so it follows the paper editing workflow:

```bash
mkdir -p ~/.codex/skills
cp -a skill/lyx-paper-editing ~/.codex/skills/
```

If you use a custom Codex skills directory, copy the skill there instead. Other MCP clients can use the server without the skill.

Edit `config.toml`: set `binary` to the absolute LyX path, `runtime_root` to a writable directory (the default follows Python’s temporary-directory environment), and `allowed_roots` to the **absolute directories** containing the papers and persistent exports. The placeholder `/absolute/path/to/papers` must be replaced. A paper outside these roots is rejected. `config.toml` is not tracked by Git.

For other LyX versions, `[lyx].profile_seed_dir` supplies a user directory prepared by that version so the server can start with a compatible isolated profile.

Configure your MCP client to start the server over **stdio**. Use the absolute path to this repository's `.venv/bin/lyx-mcp` as `command`, and set `LYX_MCP_CONFIG` to the absolute path of `config.toml` in its environment. The client launches the command when needed; a separate permanently running server is unnecessary. To run it manually, start the command below; it waits for MCP requests on stdin and can be stopped with Ctrl+C:

```bash
LYX_MCP_CONFIG="$PWD/config.toml" .venv/bin/lyx-mcp
```

The server writes only MCP protocol traffic to stdout. LyX stdout and stderr go to files in the isolated runtime directory.

## Agent interface

The default MCP surface has four tools:

| Tool | Purpose |
| --- | --- |
| `lyx_read` | Versioned state, outline, scoped text/source/nodes, search, native exports, cached builds and artifacts, optional PDF inspection |
| `lyx_apply_edits` | One version-checked mixed transaction with preflight, protection assertions, verification, one compilation, and optional final PDF delivery |
| `lyx_compare` | Two/three-way text hunks, unchanged context, conflicts, and selective reapplication |
| `lyx_job` | Status, bounded waiting, and cancellation with terminal transaction and recovery outcomes |

Read a Section or paragraph before editing. Node IDs are bound to its SHA256. The source-backed read avoids LyX IPC and hidden-note search ambiguity; whole-document native exports remain explicit requests. Responses are bounded and paginated.

```json
{
  "path": "/absolute/path/to/paper.lyx",
  "expected_sha256": "SHA256_FROM_READ",
  "operations": [
    {
      "id": "wording",
      "op": "replace_text",
      "node_id": "PARAGRAPH_ID_FROM_READ",
      "old_text": "The method achieve better results.",
      "new_text": "The method achieves better results."
    }
  ],
  "validation": {"compile": true, "preserve_unedited_insets": true},
  "output_path": "/absolute/path/to/final-tracked.pdf"
}
```

`operations` also supports citations, explicit paragraph splitting/joining, layout and passage moves, formula/reference updates, table cells/captions, reviewed Section imports, revision normalization, and selected comparison hunks. Cross-inset replacements retain typed inset tokens and list their IDs in `preserve_insets`. Every operation resolves against one baseline. Invalid operations are reported together before mutation. Structural operations report whether LyX can visibly track them.

The server applies source patches to a disposable candidate, loads and saves it once in isolated LyX, verifies accepted content and inset properties, and compiles before an atomic target replacement. Cancellation before commit leaves the target unchanged. Deadline/recovery results expose the failing stage, transaction status and whether retrying is safe. A Linux asynchronous pipe transport avoids blocking stdio worker reads.

A successful compile returns `build_id` and PDF/LaTeX/log/auxiliary handles. `lyx_read(validate=true)` and artifact export reuse the build while source and dependency hashes match. `lyx_read(build_id=...,artifact="manifest")` provides all retained file handles, diagnostics, and citation/reference mappings; textual artifact retrieval supports offsets and limits. `output_path` saves a new artifact in an allowed directory. Session artifacts otherwise expire at shutdown. A `pdf` optional dependency enables annotation extraction and page rendering through read modes; install it with `pip install -e '.[pdf]'`.

The Python service's older methods remain for compatibility; old MCP convenience tool names have been consolidated. Restart the MCP connection and update the bundled [editing skill](skill/lyx-paper-editing/SKILL.md) together. See [interface design and limits](docs/interface.md) for the contract. Scoped native LaTeX exports and automatic reapplication of structural/inset conflicts are not implemented; use scoped source/nodes and explicit operations for those cases. Multi-file master builds have a staging implementation but need project-specific integration checks.

See the [design notes](docs/design.md#进程隔离与清理) for process isolation and cleanup.

## Tests

```bash
PYTHONPATH=src .venv/bin/python -m mypy src
.venv/bin/ruff check src tests
```

Run the full suite with local LyX and TeX installations. The standalone PDF test also uses `pdftotext` from Poppler.

```bash
LYX_MCP_RUN_STDIO_TEST=1 PYTHONPATH=src .venv/bin/python -m pytest -q
```
