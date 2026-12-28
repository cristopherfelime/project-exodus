"""Unit tests for isolated LibreOffice visual QA, PNG checks, and CI workflow YAML."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from PIL import Image, ImageDraw

from exodus.qa import (
    APT_INSTALL_CMD,
    QaBinaryNotFoundError,
    QaConversionError,
    VisualQaError,
    assert_visual_qa_passed,
    export_pptx_to_pngs,
    find_libreoffice_binary,
    find_poppler_binary,
    parse_pdffonts_output,
    verify_slide_pngs,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

SAMPLE_PDFFONTS_STDOUT = """\
name                                 type              encoding         emb sub uni object ID
------------------------------------ ----------------- ---------------- --- --- --- ---------
AAAAAA+Carlito-Bold                  CID TrueType      Identity-H       yes yes yes     12  0
BBBBBB+Carlito                       TrueType          WinAnsi          yes yes yes     14  0
CCCCCC+Carlito-Bold                  CID TrueType      Identity-H       yes yes yes     18  0
LiberationSans                       Type 1            Custom           no  no  no      21  0
"""


def _make_rich_slide_png(
    path: Path,
    *,
    width: int = 2000,
    height: int = 1125,
) -> Path:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, width, 160], fill=(31, 58, 95))
    draw.rectangle([100, 260, 620, 560], fill=(232, 163, 61))
    draw.rectangle([700, 260, 1220, 560], fill=(60, 141, 122))
    draw.rectangle([1300, 260, 1880, 560], fill=(26, 26, 26))
    draw.rectangle([100, 660, 1880, 960], fill=(107, 114, 128))
    img.save(path, format="PNG")
    return path


def _make_blank_slide_png(
    path: Path,
    *,
    width: int = 2000,
    height: int = 1125,
) -> Path:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    img.save(path, format="PNG")
    return path


def _patch_qa_binaries(monkeypatch: pytest.MonkeyPatch, *, include_pdffonts: bool = True) -> None:
    monkeypatch.setattr(
        "exodus.qa.libreoffice.find_libreoffice_binary",
        lambda: "/usr/bin/libreoffice",
    )

    def fake_poppler(name: str) -> str:
        if name == "pdffonts" and not include_pdffonts:
            raise QaBinaryNotFoundError(f"missing {name}: {APT_INSTALL_CMD}")
        return f"/usr/bin/{name}"

    monkeypatch.setattr("exodus.qa.libreoffice.find_poppler_binary", fake_poppler)


def _ok_proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class TestBinaryDiscovery:
    def test_find_libreoffice_prefers_usr_bin(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("exodus.qa.libreoffice._is_executable_file", lambda _p: True)
        monkeypatch.setattr("exodus.qa.libreoffice.shutil.which", lambda _n: "/opt/soffice")

        assert find_libreoffice_binary() == "/usr/bin/libreoffice"

    def test_find_libreoffice_falls_back_to_which(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("exodus.qa.libreoffice._is_executable_file", lambda _p: False)
        monkeypatch.setattr(
            "exodus.qa.libreoffice.shutil.which",
            lambda name: "/usr/local/bin/soffice" if name == "soffice" else None,
        )

        assert find_libreoffice_binary() == "/usr/local/bin/soffice"

    def test_find_libreoffice_missing_raises_with_apt_instructions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("exodus.qa.libreoffice._is_executable_file", lambda _p: False)
        monkeypatch.setattr("exodus.qa.libreoffice.shutil.which", lambda _n: None)

        with pytest.raises(QaBinaryNotFoundError) as exc_info:
            find_libreoffice_binary()

        message = str(exc_info.value)
        assert "fonts-crosextra-carlito" in message
        assert "libreoffice-impress" in message
        assert "poppler-utils" in message

    def test_find_poppler_binary_found_and_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "exodus.qa.libreoffice.shutil.which",
            lambda name: "/usr/bin/pdftoppm" if name == "pdftoppm" else None,
        )

        assert find_poppler_binary("pdftoppm") == "/usr/bin/pdftoppm"

        with pytest.raises(QaBinaryNotFoundError) as exc_info:
            find_poppler_binary("pdffonts")

        assert "fonts-crosextra-carlito" in str(exc_info.value)
        assert "poppler-utils" in str(exc_info.value)


class TestPdffontsParser:
    def test_parses_unique_names_and_strips_subset_prefix(self) -> None:
        assert parse_pdffonts_output(SAMPLE_PDFFONTS_STDOUT) == [
            "Carlito-Bold",
            "Carlito",
            "LiberationSans",
        ]

    def test_returns_empty_for_missing_separator(self) -> None:
        assert parse_pdffonts_output("") == []
        assert parse_pdffonts_output("Error: couldn't open file\n") == []


class TestExportPptxToPngs:
    def test_isolated_profile_cleanup_and_numeric_sort(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_qa_binaries(monkeypatch)
        pptx_path = tmp_path / "demo_2026-11.pptx"
        pptx_path.write_bytes(b"fake-pptx")
        out_dir = tmp_path / "slides"
        out_dir.mkdir()
        stale_png = out_dir / "slide-99.png"
        stale_png.write_bytes(b"stale")

        recorded_cmds: list[list[str]] = []
        recorded_kwargs: list[dict[str, Any]] = []
        seen_profiles: list[Path] = []
        seen_pdf_dirs: list[Path] = []

        def fake_runner(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
            recorded_cmds.append(cmd)
            recorded_kwargs.append(kwargs)
            exe = Path(cmd[0]).name
            if exe == "libreoffice":
                profile_arg = next(a for a in cmd if a.startswith("-env:UserInstallation="))
                profile_path = Path(profile_arg.removeprefix("-env:UserInstallation=file://"))
                assert profile_path.is_dir()
                seen_profiles.append(profile_path)
                pdf_outdir = Path(cmd[cmd.index("--outdir") + 1])
                seen_pdf_dirs.append(pdf_outdir)
                (pdf_outdir / f"{pptx_path.stem}.pdf").write_bytes(b"%PDF-1.4")
                return _ok_proc()
            if exe == "pdftoppm":
                prefix = Path(cmd[-1])
                for page in (10, 2, 1):
                    prefix.with_name(f"{prefix.name}-{page}.png").write_bytes(b"png")
                return _ok_proc()
            if exe == "pdffonts":
                return _ok_proc(stdout=SAMPLE_PDFFONTS_STDOUT)
            raise AssertionError(f"Unexpected executable: {exe}")

        result = export_pptx_to_pngs(
            pptx_path,
            out_dir,
            dpi=150,
            keep_pdf=False,
            timeout_s=45,
            runner=fake_runner,
        )
        second = export_pptx_to_pngs(
            pptx_path,
            out_dir,
            dpi=150,
            keep_pdf=False,
            timeout_s=45,
            runner=fake_runner,
        )

        assert not stale_png.exists()
        assert result.pdf_path is None
        assert [p.name for p in result.png_paths] == ["slide-1.png", "slide-2.png", "slide-10.png"]
        assert result.fonts_detected == ["Carlito-Bold", "Carlito", "LiberationSans"]
        assert seen_profiles[0] != seen_profiles[1]
        assert str(seen_profiles[0]).startswith("/tmp/lo-") or seen_profiles[0].name.startswith(
            "lo-"
        )
        assert not seen_profiles[0].exists()
        assert not seen_profiles[1].exists()
        assert not seen_pdf_dirs[0].exists()
        assert not seen_pdf_dirs[1].exists()
        assert result.profile_dir == seen_profiles[0]
        assert second.profile_dir == seen_profiles[1]
        assert all(kw["shell"] is False for kw in recorded_kwargs)
        assert all(kw["timeout"] == 45 for kw in recorded_kwargs)
        assert recorded_cmds[0][1:3] == ["--headless", "--norestore"]

    def test_keep_pdf_retains_pdf_and_cleans_profile(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_qa_binaries(monkeypatch, include_pdffonts=False)
        pptx_path = tmp_path / "demo_2026-11.pptx"
        pptx_path.write_bytes(b"fake-pptx")
        out_dir = tmp_path / "slides"

        def fake_runner(cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
            exe = Path(cmd[0]).name
            if exe == "libreoffice":
                pdf_outdir = Path(cmd[cmd.index("--outdir") + 1])
                (pdf_outdir / f"{pptx_path.stem}.pdf").write_bytes(b"%PDF-1.4")
                return _ok_proc()
            if exe == "pdftoppm":
                prefix = Path(cmd[-1])
                prefix.with_name(f"{prefix.name}-1.png").write_bytes(b"png")
                return _ok_proc()
            raise AssertionError(f"Unexpected executable: {exe}")

        result = export_pptx_to_pngs(pptx_path, out_dir, keep_pdf=True, runner=fake_runner)

        assert result.pdf_path == out_dir / "demo_2026-11.pdf"
        assert result.pdf_path.is_file()
        assert not result.profile_dir.exists()
        assert result.fonts_detected == []

    def test_cleans_profile_on_libreoffice_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_qa_binaries(monkeypatch)
        pptx_path = tmp_path / "demo_2026-11.pptx"
        pptx_path.write_bytes(b"fake-pptx")
        out_dir = tmp_path / "slides"
        captured_profiles: list[Path] = []
        captured_pdf_dirs: list[Path] = []

        def fake_runner(cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
            profile_arg = next(a for a in cmd if a.startswith("-env:UserInstallation="))
            captured_profiles.append(
                Path(profile_arg.removeprefix("-env:UserInstallation=file://"))
            )
            captured_pdf_dirs.append(Path(cmd[cmd.index("--outdir") + 1]))
            return _ok_proc(returncode=1, stderr="conversion crash")

        with pytest.raises(QaConversionError, match="conversion crash"):
            export_pptx_to_pngs(pptx_path, out_dir, runner=fake_runner)

        assert len(captured_profiles) == 1
        assert not captured_profiles[0].exists()
        assert not captured_pdf_dirs[0].exists()

    def test_cleans_profile_on_timeout(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _patch_qa_binaries(monkeypatch)
        pptx_path = tmp_path / "demo_2026-11.pptx"
        pptx_path.write_bytes(b"fake-pptx")
        out_dir = tmp_path / "slides"
        captured_profiles: list[Path] = []

        def fake_runner(cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
            profile_arg = next(a for a in cmd if a.startswith("-env:UserInstallation="))
            captured_profiles.append(
                Path(profile_arg.removeprefix("-env:UserInstallation=file://"))
            )
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=10)

        with pytest.raises(QaConversionError, match="timed out"):
            export_pptx_to_pngs(pptx_path, out_dir, timeout_s=10, runner=fake_runner)

        assert len(captured_profiles) == 1
        assert not captured_profiles[0].exists()

    def test_missing_pptx_raises_file_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            export_pptx_to_pngs(tmp_path / "missing.pptx", tmp_path / "out")


class TestVerifySlidePngs:
    def test_passes_for_eight_rich_slides_and_carlito(self, tmp_path: Path) -> None:
        pngs = [_make_rich_slide_png(tmp_path / f"slide-{i}.png") for i in range(1, 9)]

        report = verify_slide_pngs(
            pngs,
            fonts_detected=["Carlito-Bold", "LiberationSans"],
            require_carlito=True,
        )

        assert report.passed is True
        assert report.slide_count == 8
        assert report.errors == []
        assert report.fonts_checked == ["Carlito-Bold", "LiberationSans"]
        assert_visual_qa_passed(report)

    def test_fails_on_wrong_page_count(self, tmp_path: Path) -> None:
        pngs = [_make_rich_slide_png(tmp_path / f"slide-{i}.png") for i in range(1, 8)]

        report = verify_slide_pngs(pngs)

        assert report.passed is False
        assert report.slide_count == 7
        assert any("Expected 8 slide PNGs, found 7" in err for err in report.errors)
        with pytest.raises(VisualQaError):
            assert_visual_qa_passed(report)

    def test_fails_on_blank_all_white_slide(self, tmp_path: Path) -> None:
        pngs = [_make_rich_slide_png(tmp_path / f"slide-{i}.png") for i in range(1, 8)]
        pngs.append(_make_blank_slide_png(tmp_path / "slide-8.png"))

        report = verify_slide_pngs(pngs)

        assert report.passed is False
        assert any("slide-8.png" in err and "blank" in err for err in report.errors)
        assert any("slide-8.png" in err and "variance" in err for err in report.errors)

    def test_fails_on_wrong_resolution(self, tmp_path: Path) -> None:
        pngs = [_make_rich_slide_png(tmp_path / f"slide-{i}.png") for i in range(1, 8)]
        pngs.append(_make_rich_slide_png(tmp_path / "slide-8.png", width=800, height=600))

        report = verify_slide_pngs(pngs)

        assert report.passed is False
        assert any("800x600" in err for err in report.errors)

    def test_enforces_require_carlito(self, tmp_path: Path) -> None:
        pngs = [_make_rich_slide_png(tmp_path / f"slide-{i}.png") for i in range(1, 9)]

        missing_report = verify_slide_pngs(
            pngs,
            fonts_detected=["LiberationSans", "DejaVuSans"],
            require_carlito=True,
        )
        assert missing_report.passed is False
        assert any("Carlito" in err for err in missing_report.errors)

        case_insensitive_report = verify_slide_pngs(
            pngs,
            fonts_detected=["carlito"],
            require_carlito=True,
        )
        assert case_insensitive_report.passed is True


class TestCiWorkflow:
    def test_workflow_yaml_contains_required_jobs_and_fonts(self) -> None:
        raw_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
        workflow = yaml.safe_load(raw_text)

        assert workflow["permissions"] == {"contents": "read"}
        jobs = workflow["jobs"]
        expected_jobs = {
            "lint-test",
            "pipeline",
            "visual-qa",
            "site-build",
            "deploy",
            "dbt-oss-compat",
        }
        assert expected_jobs.issubset(jobs.keys())
        assert "fonts-crosextra-carlito" in raw_text
        assert jobs["visual-qa"]["needs"] == "pipeline"
        assert jobs["site-build"]["needs"] == "visual-qa"
        assert jobs["deploy"]["needs"] == "site-build"
        assert jobs["deploy"]["environment"] == "production"
        assert jobs["dbt-oss-compat"]["continue-on-error"] is True
        assert "workflow_dispatch" in jobs["dbt-oss-compat"]["if"]
