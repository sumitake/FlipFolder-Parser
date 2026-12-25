"""Regression tests for optional features and failed extraction cleanup."""

import builtins
import json
from unittest.mock import MagicMock

import pymupdf

import flip_folder_tool as tool


def test_cache_save_failure_keeps_previous_manifest(temp_dir, monkeypatch, caplog):
    old_cache = {"old": {"hash": "previous"}}
    tool.save_cache(str(temp_dir), old_cache)

    def fail_replace(*args):
        raise OSError("simulated cache failure")

    monkeypatch.setattr(tool.os, "replace", fail_replace)
    tool.save_cache(str(temp_dir), {"new": {"hash": "new"}})

    assert tool.load_cache(str(temp_dir)) == old_cache
    assert "Could not save extraction cache" in caplog.text
    assert "simulated cache failure" in caplog.text


def test_render_failure_closes_output_and_preserves_primary_error(temp_dir, monkeypatch, caplog):
    output_doc = MagicMock(is_closed=False)
    input_doc = MagicMock(is_closed=False)
    input_doc.__len__.return_value = 1
    input_doc.close.side_effect = OSError("close failure")
    monkeypatch.setattr(tool.pymupdf, "open", MagicMock(side_effect=[output_doc, input_doc]))
    monkeypatch.setattr(tool, "process_half_sheet", MagicMock(side_effect=RuntimeError("render failure")))
    monkeypatch.setattr(tool.Path, "unlink", MagicMock(side_effect=OSError("temporary removal failure")))

    result = tool._render_and_save_chart_worker({
        "pdf_path": "synthetic.pdf",
        "item": {"title": "Synthetic", "pages": [(0, "full")]},
        "output_dir": str(temp_dir),
        "dpi": 100,
        "do_deskew": False,
        "highlight_amber": False,
        "amber_opacity": 0.2,
        "target_w_pt": 504.0,
        "target_h_pt": 360.0,
        "margin_pt": 14.0,
    })

    assert not result["success"]
    assert result["error"] == "render failure"
    output_doc.close.assert_called_once()
    input_doc.close.assert_called_once()
    assert "close failure" in caplog.text
    assert "temporary removal failure" in caplog.text


def test_no_catalog_match_returns_none(temp_dir, capsys):
    pdf = temp_dir / "synthetic.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(pdf)
    manifest = temp_dir / "manifest.json"
    manifest.write_text(json.dumps([{"title": "Sample", "pages": [{"page": 1, "section": "top"}]}]))

    result = tool.process_packet(
        str(pdf), manifest_path=str(manifest),
        output_dir=str(temp_dir / "output"), only="not_present",
    )

    assert result is None
    assert "No arrangements matched" in capsys.readouterr().out
    assert not list((temp_dir / "output").iterdir())


def test_auto_catalog_without_vision_uses_embedded_text(temp_dir, monkeypatch, capsys):
    pdf = temp_dir / "synthetic.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 40), "Synthetic example")
        doc.save(pdf)
    real_import = builtins.__import__

    def without_vision(name, *args, **kwargs):
        if name == "Vision":
            raise ImportError("Vision is unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_vision)
    monkeypatch.setattr(tool, "is_half_sheet_blank", lambda _doc, _idx, section: section == "bottom")
    output_manifest = temp_dir / "auto.json"

    catalog = tool.auto_catalog_pdf(str(pdf), str(output_manifest))

    assert catalog == [{"title": "Synthetic_example", "pages": [{"page": 1, "section": "top"}]}]
    assert json.loads(output_manifest.read_text()) == catalog
    assert "OCR: Embedded text" in capsys.readouterr().out
