import asyncio
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from lyx_mcp.client import LyXClient
from lyx_mcp.config import Config, load_config
from lyx_mcp.document import (
    authorize,
    fingerprint,
    header,
    import_tracked_range,
    reject_newer_autosave,
    restore,
    snapshot,
)
from lyx_mcp.edit import EditSpec, plan, validate_source_spans
from lyx_mcp.errors import ConflictError, LyXMCPError
from lyx_mcp.protocol import command, parse
from lyx_mcp.revision import normalize_revision_markup
from lyx_mcp.service import ExportFormat, LyXService

FIXTURE = Path(__file__).parent / "fixtures" / "simple.lyx"


def test_profile_seed_falls_back_to_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    environment_seed = tmp_path / "environment"
    configured_seed = tmp_path / "configured"
    monkeypatch.setenv("LYX_MCP_PROFILE_SEED_DIR", str(environment_seed))
    assert Config().profile_seed_dir == environment_seed

    config_file = tmp_path / "config.toml"
    monkeypatch.setenv("LYX_MCP_CONFIG", str(config_file))
    config_file.write_text("[lyx]\n")
    assert load_config().profile_seed_dir == environment_seed
    config_file.write_text(f'[lyx]\nprofile_seed_dir = "{configured_seed}"\n')
    assert load_config().profile_seed_dir == configured_seed


@pytest.mark.parametrize(
    ("export_format", "log_scenario"),
    (
        ("text", "none"),
        ("pdf2", "new"),
        ("pdf2", "same_size_rewrite"),
        ("pdf2", "identical_rewrite"),
        ("pdf2", "stale_success"),
    ),
)
def test_export_uses_new_files_and_ignores_old_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    export_format: ExportFormat,
    log_scenario: str,
) -> None:
    target = tmp_path / "document.lyx"
    service = LyXService(Config(export_timeout_sec=0.6))
    temp = tmp_path / "compiler"
    temp.mkdir()
    service.runtime.layout = Mock(exports=tmp_path, temp=temp, logs=tmp_path)
    service.runtime.process = Mock()
    service.runtime.process.poll.return_value = None
    monkeypatch.setattr(service.runtime, "_stderr_tail", lambda: "")
    monkeypatch.setattr(service.runtime, "abort", AsyncMock())
    client = Mock(spec=LyXClient)
    service.runtime.client = client

    started = time.time_ns()
    monkeypatch.setattr(time, "time_ns", lambda: started)
    stale = temp / "stale.log"
    stale.write_text("! LaTeX Error: unrelated compilation\n")
    stale_mtime = started - 20_000_000
    os.utime(stale, ns=(stale_mtime, stale_mtime))
    content = b"%PDF-fake\n%%EOF\n" if export_format == "pdf2" else b"Exported text\n"
    success_log = "Output written on document.pdf\n"
    active_log = temp / "document.log"
    original_metadata = None
    if log_scenario in ("same_size_rewrite", "identical_rewrite", "stale_success"):
        if log_scenario == "same_size_rewrite":
            old_log = "! stale error".ljust(len(success_log) - 1) + "\n"
            assert len(old_log) == len(success_log)
        else:
            old_log = success_log
        active_log.write_text(old_log)
        original_metadata = active_log.stat()
        real_stat = Path.stat

        def stat_with_coarse_precision(path: Path, *, follow_symlinks: bool = True):
            if path == active_log:
                return original_metadata
            return real_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", stat_with_coarse_precision)

    async def call(function: str, argument: str = "", timeout: float | None = None) -> str:
        if function == "server-get-filename":
            return str(target)
        if function == "buffer-export":
            output = Path(argument.split(" ", 1)[1])
            output.write_bytes(content)
            export_mtime = started - 5_000_000
            os.utime(output, ns=(export_mtime, export_mtime))
            if export_format == "pdf2":
                generated = temp / "document.pdf"
                generated.write_bytes(content)
                if log_scenario != "stale_success":
                    active_log.write_text(success_log)
                    os.utime(active_log, ns=(export_mtime, export_mtime))
                    if original_metadata is not None:
                        assert active_log.stat() == original_metadata
        return ""

    client.call.side_effect = call
    if log_scenario == "stale_success":
        with pytest.raises(LyXMCPError, match="did not produce pdf2 output") as error:
            asyncio.run(service._export(target, export_format))
        assert error.value.code == "EXPORT_TIMEOUT"
    else:
        assert asyncio.run(service._export(target, export_format)).read_bytes() == content


def test_protocol_framing_and_response() -> None:
    assert command("client", "self-insert", "é:a") == b"LYXCMD:client:self-insert:\xc3\xa9:a\n"
    assert parse(b"INFO:client:server-get-filename:/tmp/a:b.lyx\n").payload == "/tmp/a:b.lyx"
    assert parse(b"LYXSRV:client:hello\n").function == "hello"
    with pytest.raises(LyXMCPError, match="line break"):
        command("client", "self-insert", "a\nb")
    with pytest.raises(LyXMCPError, match="invalid LyXServer"):
        command("bad:client", "self-insert", "a")


def test_planner_disambiguation_and_overlap() -> None:
    baseline = "Alpha beta. Alpha BETA. alpha tail. Gamma.\n\n"
    with pytest.raises(LyXMCPError, match="2 matches"):
        plan(baseline, [EditSpec(op="replace", old_text="Alpha", new_text="New")])
    edits, expected = plan(
        baseline,
        [
            EditSpec(op="replace", old_text="Alpha", new_text="New", context_after=" beta."),
            EditSpec(op="replace", old_text="Gamma", new_text="Delta"),
        ],
    )
    assert [edit.index for edit in edits] == [1, 0]
    assert expected == "New beta. Alpha BETA. alpha tail. Delta.\n\n"
    with pytest.raises(LyXMCPError, match="overlap"):
        plan(
            baseline,
            [
                EditSpec(op="replace", old_text="Alpha beta", new_text="x"),
                EditSpec(op="delete", old_text="beta"),
            ],
        )


def test_multiline_requires_paragraph_boundary() -> None:
    with pytest.raises(LyXMCPError, match="paragraph boundary"):
        plan("Alpha beta. Gamma.\n\n", [EditSpec(op="insert_after", anchor="Alpha", text="A\nB")])
    _, expected = plan("Alpha beta.\n\n", [EditSpec(op="insert_after", anchor="Alpha beta.", text="\nMore")])
    assert expected == "Alpha beta.\n\nMore\n\n"


def test_replacement_granularity_matches_the_real_change() -> None:
    sentence = "The method achieve better results."
    edits, expected = plan(
        sentence,
        [EditSpec(op="replace", old_text=sentence, new_text="The method achieves better results.")],
    )
    assert edits[0].target == "achieve"
    assert edits[0].replacement == "achieves"
    assert expected == "The method achieves better results."
    rewritten, _ = plan(
        sentence,
        [EditSpec(op="replace", old_text=sentence, new_text="Our revised method performs well in the experiments.")],
    )
    assert rewritten[0].target == sentence[:-1]
    with pytest.raises(LyXMCPError, match="identical"):
        plan(sentence, [EditSpec(op="replace", old_text=sentence, new_text=sentence)])
    dash, _ = plan(
        "Values from 3--7.",
        [EditSpec(op="replace", old_text="3--7", new_text="3-7")],
    )
    assert dash[0].target == "3--7"
    assert dash[0].replacement == "3-7"


def test_normalize_fragmented_text_and_unsafe_ert() -> None:
    source = (
        b"\\change_deleted 0 100\nWe\n\\change_inserted 0 100\nThey\n\\change_unchanged\n \n"
        b"\\change_deleted 0 100\nuse\n\\change_inserted 0 100\ntest\n\\change_unchanged\n \n"
        b"\\change_deleted 0 100\nwords\n\\change_inserted 0 100\nphrases\n\\change_unchanged\n"
        b"\\change_deleted 0 100\n\\begin_inset ERT\nstatus open\n"
        b"\\begin_layout Plain Layout\n\\backslash\nresizebox{0.5\\backslash\ntextwidth}{!}{\n"
        b"\\end_layout\n\\end_inset\n"
        b"\\change_inserted 0 100\n\\begin_inset ERT\nstatus collapsed\n"
        b"\\begin_layout Plain Layout\n\\backslash\nresizebox{\\backslash\ncolumnwidth}{!}{\n"
        b"\\end_layout\n\\end_inset\n\\change_unchanged\n"
    )
    normalized, groups, accepted = normalize_revision_markup(source, 0, 100)
    assert groups == 1
    assert accepted == 1
    assert normalized.count(b"\\change_deleted") == 1
    assert b"We\n \nuse\n \nwords" in normalized
    assert b"They\n \ntest\n \nphrases" in normalized
    assert b"resizebox{0.5" not in normalized
    assert b"resizebox{\\backslash\ncolumnwidth}" in normalized


def test_formula_spanning_text_is_rejected_before_edit() -> None:
    baseline = "Alpha x beta.\n\n"
    edits, _ = plan(baseline, [EditSpec(op="replace", old_text="Alpha x beta", new_text="New")])
    source = "Alpha \\begin_inset Formula $x$\n\\end_inset\n beta."
    with pytest.raises(LyXMCPError, match="contiguous plain text"):
        validate_source_spans(source, baseline, edits)


def test_import_tracked_range_keeps_formula_and_target_outside_sections() -> None:
    target = (
        b"\\begin_header\r\n\\end_header\r\n"
        b"\\begin_layout Section\r\nStart\r\n\\end_layout\r\n"
        b"\\begin_layout Standard\r\nAlpha beta\r\n\\end_layout\r\n"
        b"\\begin_layout Section\r\nEnd\r\n\\end_layout\r\n"
        b"Outside target\r\n"
    )
    source = (
        b"\\begin_header\n\\author 0 \"Test\" \"\"\n\\end_header\n"
        b"\\begin_layout Section\nStart\n\\end_layout\n"
        b"\\begin_layout Standard\nAlpha \\begin_inset Formula $x$\n\\end_inset\n"
        b"\\change_deleted 0 1\nbeta\n\\change_inserted 0 1\ngamma\n"
        b"\\change_unchanged\n\\end_layout\n"
        b"\\begin_layout Section\nEnd\n\\end_layout\n"
        b"Outside source\n"
    )
    merged, changes = import_tracked_range(target, source, "Start", "End")
    assert changes == 2
    assert b"\\begin_inset Formula $x$\r\n" in merged
    assert b"\\author 0 \"Test\" \"\"\r\n" in merged
    assert merged.endswith(b"Outside target\r\n")
    assert b"\n" not in merged.replace(b"\r\n", b"")


def test_document_guard_and_exact_restore(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    document = allowed / "simple.lyx"
    document.write_bytes(FIXTURE.read_bytes())
    assert authorize(document, (allowed,)) == document
    assert header(document).tracking_changes is False
    original = fingerprint(document)
    saved = snapshot(document, tmp_path)
    document.write_text("changed")
    restore(document, saved)
    assert fingerprint(document) == original
    external = tmp_path / "external.lyx"
    external.write_bytes(FIXTURE.read_bytes())
    (allowed / "escape.lyx").symlink_to(external)
    with pytest.raises(LyXMCPError, match="outside allowed_roots"):
        authorize(allowed / "escape.lyx", (allowed,))
    autosave = allowed / "#simple.lyx#"
    autosave.write_bytes(b"unsaved")
    new_time = document.stat().st_mtime_ns + 1_000_000_000
    os.utime(autosave, ns=(new_time, new_time))
    with pytest.raises(ConflictError, match="newer LyX autosave"):
        reject_newer_autosave(document)
