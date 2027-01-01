#!/usr/bin/env python3
"""Kiểm thử tự động (unittest, không cần thư viện ngoài) cho skill mkv-srt-vi."""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
SRT_TOOL_PATH = SCRIPTS_DIR / "srt_tool.py"
EXTRACT_FRAMES_PATH = SCRIPTS_DIR / "extract_frames.py"
MUX_CLEANUP_PATH = SCRIPTS_DIR / "mux_vi_and_cleanup.py"
SDH_TO_ENG_PATH = SCRIPTS_DIR / "sdh_to_eng.py"

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAS_MKVMERGE = bool(shutil.which("mkvmerge"))


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


srt_tool = load_module("srt_tool_under_test", SRT_TOOL_PATH)
extract_frames = load_module("extract_frames_under_test", EXTRACT_FRAMES_PATH)
mux_cleanup = load_module("mux_vi_and_cleanup_under_test", MUX_CLEANUP_PATH)
sdh_to_eng = load_module("sdh_to_eng_under_test", SDH_TO_ENG_PATH)


def run_cli(script_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script_path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def make_stream(
    index: int,
    codec: str = "subrip",
    lang: str = "eng",
    title: str = "",
    default: int = 0,
    forced: int = 0,
    hearing_impaired: int = 0,
) -> dict:
    return {
        "index": index,
        "codec_name": codec,
        "tags": {"language": lang, "title": title},
        "disposition": {
            "default": default,
            "forced": forced,
            "hearing_impaired": hearing_impaired,
        },
    }


def make_synthetic_mkv_with_subs(out_mkv: Path, sub_specs: list[tuple[Path, str, str, int, int]]) -> None:
    """Tạo file .mkv ngắn 2s có gắn các track phụ đề text phục vụ kiểm thử ffmpeg thật.

    Mỗi phần tử sub_specs là: (srt_path, lang, title, default_flag, hearing_impaired_flag).
    """
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg
    cmd = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=4",
    ]
    for srt_path, *_ in sub_specs:
        cmd.extend(["-i", str(srt_path)])
    cmd.extend(["-map", "0:v"])
    for idx in range(len(sub_specs)):
        cmd.extend(["-map", f"{idx + 1}:s"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:s", "srt"])
    for idx, (_, lang, title, is_default, is_hi) in enumerate(sub_specs):
        cmd.extend([f"-metadata:s:s:{idx}", f"language={lang}"])
        if title:
            cmd.extend([f"-metadata:s:s:{idx}", f"title={title}"])
        disp = []
        if is_default:
            disp.append("default")
        if is_hi:
            disp.append("hearing_impaired")
        cmd.extend([f"-disposition:s:{idx}", "+".join(disp) if disp else "0"])
    cmd.append(str(out_mkv))
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Không tạo được synthetic MKV: {res.stderr}")


class ExtractSrtTests(unittest.TestCase):
    def _call_extract(self, mkv: Path, out: Path | None, streams: list[dict], list_only: bool = False):
        args = argparse.Namespace(mkv=str(mkv), out=str(out) if out else None, list=list_only)
        stdout = io.StringIO()
        stderr = io.StringIO()
        chosen_cmd: list[str] = []

        def fake_run(cmd, **_kwargs):
            chosen_cmd.extend(cmd)
            target = Path(cmd[-1])
            target.write_text(
                "1\r\n00:00:00,500 --> 00:00:02,000\r\nHello world.\r\n",
                encoding="utf-8",
                newline="",
            )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            mock.patch.object(srt_tool, "probe_subtitle_streams", return_value=streams),
            mock.patch.object(srt_tool.shutil, "which", return_value="ffmpeg"),
            mock.patch.object(srt_tool.subprocess, "run", side_effect=fake_run),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            rc = srt_tool.cmd_extract_srt(args)
        return rc, stdout.getvalue(), stderr.getvalue(), chosen_cmd

    def test_rejects_all_forbidden_tracks_without_fallback(self):
        forbidden_cases = [
            ("hearing_impaired_flag", [make_stream(2, hearing_impaired=1)]),
            ("forced_flag", [make_stream(2, forced=1)]),
            ("title_sdh", [make_stream(2, title="English [SDH]")]),
            ("title_cc", [make_stream(2, title="CC")]),
            ("title_hi", [make_stream(2, title="English (HI)")]),
            ("title_forced", [make_stream(2, title="Forced")]),
            ("title_commentary", [make_stream(2, title="Director Commentary")]),
            ("pgs_bitmap", [make_stream(2, codec="hdmv_pgs_subtitle", title="English")]),
            ("non_english", [make_stream(2, lang="spa", title="Spanish")]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            mkv = Path(tmp) / "movie.mkv"
            mkv.write_bytes(b"fake")
            out = Path(tmp) / "movie.eng.srt"
            for name, streams in forbidden_cases:
                with self.subTest(case=name):
                    rc, _, err, cmd = self._call_extract(mkv, out, streams)
                    self.assertEqual(rc, 1)
                    self.assertIn("SDH", err)
                    self.assertFalse(out.exists(), "Không được tạo file khi chỉ có track bị cấm")
                    self.assertEqual(cmd, [], "Không được gọi ffmpeg khi không có track hợp lệ")

    def test_prefers_clean_eng_over_default_sdh_and_ass(self):
        streams = [
            make_stream(2, codec="subrip", lang="eng", title="English SDH", default=1),
            make_stream(3, codec="ass", lang="eng", title="Full", default=1),
            make_stream(4, codec="subrip", lang="eng", title="Full", default=0),
            make_stream(5, codec="subrip", lang="eng", title="English", default=1),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            mkv = Path(tmp) / "movie.mkv"
            mkv.write_bytes(b"fake")
            out = Path(tmp) / "out.srt"
            rc, stdout, stderr, cmd = self._call_extract(mkv, out, streams)
            self.assertEqual(rc, 0, stderr)
            self.assertIn("0:5", cmd, "Phải ưu tiên subrip + default=1 không-SDH")
            self.assertIn("stream=5", stdout)
            self.assertTrue(out.is_file())

    def test_list_does_not_extract(self):
        streams = [make_stream(2, title="English SDH", hearing_impaired=1)]
        with tempfile.TemporaryDirectory() as tmp:
            mkv = Path(tmp) / "movie.mkv"
            mkv.write_bytes(b"fake")
            out = Path(tmp) / "out.srt"
            rc, stdout, _, cmd = self._call_extract(mkv, out, streams, list_only=True)
            self.assertEqual(rc, 0)
            self.assertIn("hearing_impaired", stdout)
            self.assertEqual(cmd, [])
            self.assertFalse(out.exists())

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg & ffprobe để test MKV thật")
    def test_real_mkv_sdh_only_fails_and_clean_eng_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sdh_srt = d / "sdh.srt"
            clean_srt = d / "clean.srt"
            sdh_srt.write_text("1\r\n00:00:00,200 --> 00:00:01,500\r\n[DOOR SLAMS]\r\n", encoding="utf-8", newline="")
            clean_srt.write_text("1\r\n00:00:00,200 --> 00:00:01,500\r\nWatch out!\r\n", encoding="utf-8", newline="")

            sdh_only_mkv = d / "sdh_only.mkv"
            make_synthetic_mkv_with_subs(sdh_only_mkv, [(sdh_srt, "eng", "English SDH", 1, 1)])
            res_fail = run_cli(SRT_TOOL_PATH, "extract-srt", str(sdh_only_mkv))
            self.assertEqual(res_fail.returncode, 1)
            self.assertFalse((d / "sdh_only.eng.srt").exists())

            mixed_mkv = d / "mixed.mkv"
            make_synthetic_mkv_with_subs(
                mixed_mkv,
                [
                    (sdh_srt, "eng", "English SDH", 1, 1),
                    (clean_srt, "eng", "English", 0, 0),
                ],
            )
            res_ok = run_cli(SRT_TOOL_PATH, "extract-srt", str(mixed_mkv))
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            out_srt = d / "mixed.eng.srt"
            self.assertTrue(out_srt.is_file())
            content = out_srt.read_text(encoding="utf-8")
            self.assertIn("Watch out!", content)
            self.assertNotIn("DOOR SLAMS", content)


class BuildAndCleanTests(unittest.TestCase):
    def test_build_auto_clean_removes_music_and_translated_credits(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:03,000\r\n<i>♪ Three things I pray ♪</i>\r\n\r\n"
            "2\r\n00:00:04,000 --> 00:00:06,000\r\n- Sure.\r\n- <i>♪ Day by day ♪</i>\r\n\r\n"
            "3\r\n00:00:07,000 --> 00:00:09,000\r\nI told you not\r\nto call again.\r\n\r\n"
            "4\r\n00:00:10,000 --> 00:00:13,000\r\nThey are hunting me down, I need someone right now to help.\r\n\r\n"
            "5\r\n00:00:14,000 --> 00:00:16,000\r\nCaptioning sponsored by\r\nCBS\r\n\r\n"
            "6\r\n00:00:16,200 --> 00:00:18,000\r\nCaptioned by\r\nMedia Access Group at WGBH\r\n"
        )
        translations = {
            "2": "- Được chứ.\n- <i>♪ Từng ngày qua ♪</i>",
            "3": "Tôi đã bảo anh\nđừng gọi nữa.",
            "4": "Họ đang truy lùng tôi ngay lúc này nên tôi cần người giúp gấp.",
            "5": "Phụ đề do CBS tài trợ",
            "6": "Thực hiện phụ đề bởi Nhóm WGBH",
        }
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            tr = d / "tr.json"
            out = d / "ep.vi.srt"
            eng.write_text(eng_srt, encoding="utf-8", newline="")
            tr.write_text(json.dumps(translations, ensure_ascii=False), encoding="utf-8")

            res = run_cli(
                SRT_TOOL_PATH, "build", str(eng), str(tr), str(out),
                "--auto-clean", "--auto-wrap",
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(out.is_file())

            raw = out.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "Không được ghi UTF-8 BOM")
            text = raw.decode("utf-8")
            self.assertNotIn("CBS", text)
            self.assertNotIn("WGBH", text)
            self.assertNotIn("♪", text)
            self.assertEqual(text.replace("\r\n", "").count("\n"), 0, "Phải dùng CRLF")

            blocks, _, _ = srt_tool.read_srt(out)
            self.assertEqual([b.index for b in blocks], [1, 2, 3])
            self.assertEqual(blocks[0].text, "Được chứ.")
            self.assertEqual(blocks[1].text, "Tôi đã bảo anh đừng gọi nữa.")
            lines_b3 = blocks[2].text.split("\n")
            self.assertEqual(len(lines_b3), 2)
            for ln in lines_b3:
                self.assertLessEqual(len(srt_tool.strip_tags(ln)), 42)

            audit = run_cli(SRT_TOOL_PATH, "audit", str(out), "--orig", str(eng))
            self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)

    def test_build_fails_when_dialogue_translation_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            tr = d / "tr.json"
            out = d / "ep.vi.srt"
            eng.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHello.\r\n", encoding="utf-8", newline="")
            tr.write_text("{}", encoding="utf-8")

            res = run_cli(SRT_TOOL_PATH, "build", str(eng), str(tr), str(out), "--auto-clean")
            self.assertEqual(res.returncode, 1)
            self.assertFalse(out.exists())

    def test_clean_subcommand_removes_music_credits_and_renumbers(self):
        sample = (
            "1\r\n00:00:01,000 --> 00:00:02,000\r\n♪ Intro ♪\r\n\r\n"
            "2\r\n00:00:03,000 --> 00:00:04,500\r\n- Hey.\r\n- ♪ Lalala ♪\r\n\r\n"
            "3\r\n00:00:05,000 --> 00:00:06,000\r\nSubtitles by Example\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "raw.srt"
            dst = Path(tmp) / "cleaned.srt"
            src.write_text(sample, encoding="utf-8", newline="")
            res = run_cli(SRT_TOOL_PATH, "clean", str(src), "--out", str(dst))
            self.assertEqual(res.returncode, 0, res.stderr)
            blocks, _, _ = srt_tool.read_srt(dst)
            self.assertEqual(len(blocks), 1)
            self.assertEqual(blocks[0].index, 1)
            self.assertEqual(blocks[0].text, "Hey.")


class WrapTests(unittest.TestCase):
    def test_unwraps_short_single_line_ignoring_italic_tags(self):
        self.assertEqual(
            srt_tool.wrap_single_text("Tôi đã bảo anh\nđừng gọi nữa.", max_line=42),
            "Tôi đã bảo anh đừng gọi nữa.",
        )
        # Độ dài hiển thị = 39 <= 42 dù raw có <i>...</i> là 46 ký tự
        italic_text = "<i>Chúng ta cần rời khỏi nơi này ngay giờ!</i>"
        self.assertEqual(len(srt_tool.strip_tags(italic_text)), 39)
        self.assertGreater(len(italic_text), 42)
        self.assertEqual(srt_tool.wrap_single_text(italic_text, max_line=42), italic_text)
        italic_wrapped = "<i>Chúng ta cần rời khỏi\nnơi này ngay giờ!</i>"
        self.assertEqual(
            srt_tool.wrap_single_text(italic_wrapped, max_line=42),
            italic_text,
        )

    def test_wraps_long_line_within_42_visible_chars(self):
        long_text = (
            "Chúng tôi đang cố hoàn tất hồ sơ pháp lý trước khi phiên tòa bắt đầu."
        )
        wrapped = srt_tool.wrap_single_text(long_text, max_line=42)
        lines = wrapped.split("\n")
        self.assertEqual(len(lines), 2)
        for ln in lines:
            self.assertLessEqual(len(ln), 42, f"Dòng vượt quá 42 ký tự: {ln!r}")

    def test_preserves_multi_speaker_lines(self):
        multi = "- Anh đi chưa?\n- Chưa, đợi chút."
        self.assertEqual(srt_tool.wrap_single_text(multi, max_line=42), multi)

    def test_leaves_complex_inline_italics_unchanged(self):
        complex_it = "Tôi gọi <i>ColtAI</i> rồi,\nhọ bảo đợi mai."
        self.assertEqual(srt_tool.wrap_single_text(complex_it, max_line=42), complex_it)


class AuditTests(unittest.TestCase):
    def _audit_text(self, text: str, raw_bytes: bytes | None = None) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.vi.srt"
            if raw_bytes is not None:
                p.write_bytes(raw_bytes)
            else:
                p.write_text(text, encoding="utf-8", newline="")
            return run_cli(SRT_TOOL_PATH, "audit", str(p))

    def test_audit_passes_valid_srt(self):
        valid = (
            "1\r\n00:00:01,000 --> 00:00:03,000\r\n<i>Tôi không đồng ý với điều đó đâu.</i>\r\n\r\n"
            "2\r\n00:00:03,100 --> 00:00:05,000\r\n- Thật sao?\r\n- Thật đấy.\r\n"
        )
        res = self._audit_text(valid)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("[PASS]", res.stdout)
        self.assertNotIn("[WARN]", res.stdout)

    def test_audit_catches_errors(self):
        cases = [
            (
                "overlap",
                "1\r\n00:00:01,000 --> 00:00:04,000\r\nMột.\r\n\r\n"
                "2\r\n00:00:03,500 --> 00:00:05,000\r\nHai.\r\n",
                "chồng lấn",
            ),
            (
                "start_ge_end",
                "1\r\n00:00:04,000 --> 00:00:04,000\r\nHỏng.\r\n",
                "start >= end",
            ),
            (
                "bad_numbering",
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nMột.\r\n\r\n"
                "3\r\n00:00:03,000 --> 00:00:04,000\r\nBa.\r\n",
                "Sai số thứ tự",
            ),
            (
                "unbalanced_italic_open",
                "1\r\n00:00:01,000 --> 00:00:02,000\r\n<i>Thiếu thẻ đóng.\r\n",
                "Lệch thẻ <i>/</i>",
            ),
            (
                "unbalanced_italic_close",
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nThiếu thẻ mở.</i>\r\n",
                "Lệch thẻ <i>/</i>",
            ),
            (
                "stray_music",
                "1\r\n00:00:01,000 --> 00:00:02,000\r\n♪ Đang hát ♪\r\n",
                "♪",
            ),
            (
                "stray_credit",
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nCaptioning sponsored by CBS\r\n",
                "credit phụ đề",
            ),
            (
                "over_2_lines",
                "1\r\n00:00:01,000 --> 00:00:03,000\r\nMột\r\nHai\r\nBa\r\n",
                "> 2 dòng",
            ),
            (
                "over_42_chars",
                "1\r\n00:00:01,000 --> 00:00:03,000\r\n" + ("a" * 43) + "\r\n",
                "> 42 ký tự",
            ),
        ]
        for name, content, expected in cases:
            with self.subTest(case=name):
                res = self._audit_text(content)
                self.assertEqual(res.returncode, 1, f"{name} phải fail: {res.stdout}")
                self.assertIn(expected, res.stdout)

    def test_audit_warns_on_bom_lf_short_wrap_and_lone_dash(self):
        content = (
            "1\n00:00:01,000 --> 00:00:02,500\nTôi biết\nrồi mà.\n\n"
            "2\n00:00:03,000 --> 00:00:04,500\n- Chào anh.\n"
        )
        res = self._audit_text("", raw_bytes=b"\xef\xbb\xbf" + content.encode("utf-8"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("UTF-8 BOM", res.stdout)
        self.assertIn("LF đơn", res.stdout)
        self.assertIn("bị ngắt dòng", res.stdout)
        self.assertIn("dấu '- ' đầu câu", res.stdout)


class ExtractFramesTests(unittest.TestCase):
    def test_parse_srt_handles_bom_crlf_and_skips_bad_chunks(self):
        raw = (
            "\ufeff1\r\n00:00:01,250 --> 00:00:03,000\r\nHello\r\nworld.\r\n\r\n"
            "bad_index\r\n00:00:04,000 --> 00:00:05,000\r\nSkip me.\r\n\r\n"
            "2\r\n00:00:06,500 --> 00:00:07,500\r\nLine two.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "sample.srt"
            srt.write_bytes(raw.encode("utf-8"))
            with redirect_stderr(io.StringIO()):
                blocks = extract_frames.parse_srt(srt)
            self.assertEqual(len(blocks), 2)
            self.assertEqual(blocks[0].index, 1)
            self.assertEqual(blocks[0].start_time, "00:00:01.250")
            self.assertEqual(blocks[1].index, 2)
            self.assertEqual(blocks[1].start_time, "00:00:06.500")

    def test_is_non_dialogue(self):
        self.assertTrue(extract_frames.is_non_dialogue("<i>♪ Three things I pray ♪</i>"))
        self.assertTrue(extract_frames.is_non_dialogue("Captioning sponsored by\nCBS"))
        self.assertTrue(extract_frames.is_non_dialogue("   "))
        self.assertFalse(extract_frames.is_non_dialogue("Hello there."))
        self.assertFalse(extract_frames.is_non_dialogue("- Sure.\n- <i>♪ Day by day ♪</i>"))

    def test_parse_grid_validation(self):
        self.assertEqual(extract_frames.parse_grid("4x4"), (4, 4))
        self.assertEqual(extract_frames.parse_grid("2X3"), (2, 3))
        for bad in ("0x4", "7x7", "abc", "4"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    extract_frames.parse_grid(bad)

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test trích xuất lưới thật")
    def test_real_grid_extraction_skips_non_dialogue_and_cleans_tiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sub = d / "ep.srt"
            sub.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,600\r\n<i>♪ Intro song ♪</i>\r\n\r\n"
                "2\r\n00:00:00,800 --> 00:00:01,200\r\nLine A.\r\n\r\n"
                "3\r\n00:00:01,400 --> 00:00:01,800\r\nLine B.\r\n\r\n"
                "4\r\n00:00:02,000 --> 00:00:02,400\r\nLine C.\r\n\r\n"
                "5\r\n00:00:02,600 --> 00:00:03,000\r\nCaptioning sponsored by CBS\r\n\r\n"
                "6\r\n00:00:03,200 --> 00:00:03,600\r\nLine D.\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sub, "eng", "English", 1, 0)])
            out_dir = d / "frames"

            res = run_cli(
                EXTRACT_FRAMES_PATH,
                str(mkv), str(sub), "1",
                "--grid", "2x2",
                "--start-block", "1",
                "--end-block", "6",
                "--out-dir", str(out_dir),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            grids = sorted(out_dir.glob("grid_*.jpg"))
            tiles = list(out_dir.glob("frame_*.jpg"))
            self.assertEqual(len(grids), 1, f"Mong đợi 1 lưới từ 4 frame thoại, nhận: {grids}")
            self.assertEqual(grids[0].name, "grid_0002_0006.jpg")
            self.assertGreater(grids[0].stat().st_size, 0)
            self.assertEqual(tiles, [], "Phải tự xóa tile lẻ sau khi ghép lưới")

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test giữ ảnh cũ khi zoom --start-block/--end-block")
    def test_partial_zoom_preserves_existing_grids(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sub = d / "ep.srt"
            sub.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,600\r\nLine 1.\r\n\r\n"
                "2\r\n00:00:00,800 --> 00:00:01,200\r\nLine 2.\r\n\r\n"
                "3\r\n00:00:01,600 --> 00:00:02,000\r\nLine 3.\r\n\r\n"
                "4\r\n00:00:02,400 --> 00:00:02,800\r\nLine 4.\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sub, "eng", "English", 1, 0)])
            out_dir = d / "frames"

            res_full = run_cli(
                EXTRACT_FRAMES_PATH, str(mkv), str(sub), "1",
                "--grid", "2x2", "--out-dir", str(out_dir),
            )
            self.assertEqual(res_full.returncode, 0, res_full.stdout + res_full.stderr)
            self.assertTrue((out_dir / "grid_0001_0004.jpg").is_file())

            res_zoom = run_cli(
                EXTRACT_FRAMES_PATH, str(mkv), str(sub), "1",
                "--start-block", "2", "--end-block", "3",
                "--out-dir", str(out_dir),
            )
            self.assertEqual(res_zoom.returncode, 0, res_zoom.stdout + res_zoom.stderr)
            self.assertTrue((out_dir / "grid_0001_0004.jpg").is_file(), "Không được xóa lưới cũ khi chạy zoom")
            self.assertTrue((out_dir / "frame_0002.jpg").is_file())
            self.assertTrue((out_dir / "frame_0003.jpg").is_file())

            manifest = json.loads((out_dir / "frames_map.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["sheets"]), 1)
            self.assertEqual(manifest["sheets"][0]["blocks"], [1, 2, 3, 4])
            self.assertEqual([f["block"] for f in manifest["frames"]], [2, 3])

    def test_select_smart_blocks_forces_gap_and_thins_dense_scene(self):
        blocks = [
            extract_frames.SubtitleBlock(1, "00:00:01.000", "a", 1000, 1500),
            extract_frames.SubtitleBlock(2, "00:00:01.600", "b", 1600, 2100),  # gap 100
            extract_frames.SubtitleBlock(3, "00:00:02.200", "c", 2200, 2700),  # gap 100
            extract_frames.SubtitleBlock(4, "00:00:02.800", "d", 2800, 3300),  # gap 100
            extract_frames.SubtitleBlock(5, "00:00:03.400", "e", 3400, 3900),  # gap 100 -> dense_step=4 hits!
            extract_frames.SubtitleBlock(6, "00:00:04.000", "f", 4000, 4500),  # gap 100
            extract_frames.SubtitleBlock(7, "00:00:06.500", "g", 6500, 7000),  # gap 2000 >= 1500 -> forced!
            extract_frames.SubtitleBlock(8, "00:00:07.100", "h", 7100, 7600),  # gap 100
        ]
        chosen = extract_frames.select_smart_blocks(blocks, gap_threshold_ms=1500, dense_step=4)
        self.assertEqual([b.index for b in chosen], [1, 5, 7])

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test --smart --keyframes-only và frames_map.json")
    def test_smart_keyframes_only_grid_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sub = d / "ep.srt"
            sub.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,400\r\nDense 1.\r\n\r\n"
                "2\r\n00:00:00,500 --> 00:00:00,700\r\nDense 2.\r\n\r\n"
                "3\r\n00:00:00,800 --> 00:00:01,000\r\nDense 3.\r\n\r\n"
                "4\r\n00:00:02,800 --> 00:00:03,200\r\nNew scene!\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sub, "eng", "English", 1, 0)])
            out_dir = d / "frames"

            res = run_cli(
                EXTRACT_FRAMES_PATH, str(mkv), str(sub),
                "--smart", "--gap-threshold", "1500", "--dense-step", "5",
                "--keyframes-only", "--grid", "2x2",
                "--out-dir", str(out_dir),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            manifest_path = out_dir / "frames_map.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertTrue(manifest["smart"])
            self.assertTrue(manifest["keyframes_only"])
            self.assertEqual(manifest["sheets"][0]["file"], "grid_0001_0004.jpg")
            self.assertEqual(manifest["sheets"][0]["blocks"], [1, 4])
            self.assertGreater((out_dir / "grid_0001_0004.jpg").stat().st_size, 0)


class SilencesRangesTests(unittest.TestCase):
    def test_parse_silence_ranges_inline_and_json_file(self):
        inline = srt_tool.parse_silence_ranges(
            "00:01:00,000-00:01:05,000;00:05:10,200..00:05:14,000"
        )
        self.assertEqual(
            inline,
            [("R1", 60000, 65000), ("R2", 310200, 314000)],
        )
        with tempfile.TemporaryDirectory() as tmp:
            rf = Path(tmp) / "ranges.json"
            rf.write_text(
                json.dumps([
                    {"id": "b80", "start": "00:42:00,500", "end": "00:42:05,500"},
                    ["00:10:00,000", "00:10:03,000"],
                ]),
                encoding="utf-8",
            )
            parsed = srt_tool.parse_silence_ranges(str(rf))
            self.assertEqual(
                parsed,
                [("b80", 2520500, 2525500), ("R2", 600000, 603000)],
            )

        with self.assertRaises(ValueError):
            srt_tool.parse_silence_ranges("00:01:05,000-00:01:00,000")

    def test_cmd_silences_ranges_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            mkv = Path(tmp) / "ep.mkv"
            mkv.write_bytes(b"fake")
            args = argparse.Namespace(
                mkv=str(mkv),
                start_ts=None,
                end_ts=None,
                ranges="00:00:01,000-00:00:03,000;00:00:10,000-00:00:12,000",
                workers=2,
                json=True,
                noise=-28,
                min_dur=0.10,
            )
            stdout = io.StringIO()
            with (
                mock.patch.object(srt_tool.shutil, "which", return_value="ffmpeg"),
                mock.patch.object(
                    srt_tool,
                    "detect_silences",
                    side_effect=lambda _ff, _m, s, e, _n, _d: [(s + 900, s + 1100, 0.2)],
                ),
                redirect_stdout(stdout),
            ):
                rc = srt_tool.cmd_silences(args)
            self.assertEqual(rc, 0)
            data = json.loads(stdout.getvalue())
            self.assertEqual(len(data), 2)
            self.assertEqual(data[0]["id"], "R1")
            self.assertEqual(data[0]["silences"][0]["start"], "00:00:01,900")
            self.assertEqual(data[1]["id"], "R2")
            self.assertEqual(data[1]["silences"][0]["start"], "00:00:10,900")


class BuildOpsAndBatchDumpTests(unittest.TestCase):
    def test_structured_build_merge_split_rebalance(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:02,200\r\nI was going to sign\r\n\r\n"
            "2\r\n00:00:02,350 --> 00:00:03,800\r\nthe contract Monday.\r\n\r\n"
            "3\r\n00:00:04,500 --> 00:00:08,500\r\nThey are hunting me down right now. I need a lawyer.\r\n\r\n"
            "4\r\n00:00:09,000 --> 00:00:10,500\r\nCan you grab that...\r\n\r\n"
            "5\r\n00:00:10,700 --> 00:00:14,500\r\nbriefcase for me? We are late.\r\n\r\n"
            "6\r\n00:00:15,000 --> 00:00:16,500\r\nCaptioning sponsored by CBS\r\n"
        )
        payload = {
            "translations": {
                "6": "Phụ đề do CBS tài trợ",
            },
            "merge": [
                {"blocks": [1, 2], "text": "Tôi định ký hợp đồng vào thứ Hai."},
            ],
            "split": [
                {
                    "block": 3,
                    "parts": [
                        "Họ đang truy lùng tôi ngay lúc này.",
                        "Tôi cần luật sư.",
                    ],
                }
            ],
            "rebalance": [
                {
                    "blocks": [4, 5],
                    "parts": [
                        "Có thể lấy giúp tôi cái cặp kia không?",
                        "Chúng ta trễ mất rồi.",
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            tr = d / "ops.json"
            out = d / "ep.vi.srt"
            eng.write_text(eng_srt, encoding="utf-8", newline="")
            tr.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            res = run_cli(
                SRT_TOOL_PATH, "build", str(eng), str(tr), str(out),
                "--auto-clean", "--auto-wrap", "--gap-ms", "100",
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("1 ghép, 1 tách, 1 tái cân bằng", res.stdout)

            blocks, _, _ = srt_tool.read_srt(out)
            self.assertEqual([b.index for b in blocks], [1, 2, 3, 4, 5])
            # Merge preserves start of 1 and end of 2
            self.assertEqual((blocks[0].start_ms, blocks[0].end_ms), (1000, 3800))
            self.assertEqual(blocks[0].text, "Tôi định ký hợp đồng vào thứ Hai.")
            # Split covers [4500, 8500] with 100ms gap
            self.assertEqual(blocks[1].start_ms, 4500)
            self.assertEqual(blocks[2].end_ms, 8500)
            self.assertEqual(blocks[2].start_ms - blocks[1].end_ms, 100)
            # Rebalance covers [9000, 14500] with 100ms gap
            self.assertEqual(blocks[3].start_ms, 9000)
            self.assertEqual(blocks[4].end_ms, 14500)
            self.assertEqual(blocks[4].start_ms - blocks[3].end_ms, 100)

            audit = run_cli(SRT_TOOL_PATH, "audit", str(out), "--orig", str(eng))
            self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)

    def test_structured_build_rejects_duplicate_block_or_bad_times(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:02,000\r\nPart one\r\n\r\n"
            "2\r\n00:00:02,100 --> 00:00:03,000\r\npart two.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            out = d / "ep.vi.srt"
            eng.write_text(eng_srt, encoding="utf-8", newline="")

            dup_json = d / "dup.json"
            dup_json.write_text(
                json.dumps({
                    "merge": [{"blocks": [1, 2], "text": "Gộp."}],
                    "split": [{"block": 2, "parts": ["A.", "B."]}],
                }),
                encoding="utf-8",
            )
            r1 = run_cli(SRT_TOOL_PATH, "build", str(eng), str(dup_json), str(out))
            self.assertEqual(r1.returncode, 1)
            self.assertFalse(out.exists())

            bad_t = d / "bad_times.json"
            bad_t.write_text(
                json.dumps({
                    "translations": {"2": "Hai."},
                    "split": [{
                        "block": 1,
                        "parts": ["A.", "B."],
                        "times": [["00:00:01,000", "00:00:01,700"], ["00:00:01,500", "00:00:02,000"]],
                    }],
                }),
                encoding="utf-8",
            )
            r2 = run_cli(SRT_TOOL_PATH, "build", str(eng), str(bad_t), str(out))
            self.assertEqual(r2.returncode, 1)
            self.assertFalse(out.exists())

    def test_split_window_times_snaps_to_silence(self):
        windows = srt_tool.split_window_times(
            1000, 5000, ["Hello my friend.", "Wait."],
            gap_ms=100,
            silences=[(3700, 3900, 0.2)],
        )
        # Target by char ratio is ~4048; silence midpoint is 3800 (within radius)
        self.assertEqual(windows, [(1000, 3750), (3850, 5000)])

    def test_batch_dump_skips_music_and_emits_flags(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:02,000\r\n<i>♪ Song ♪</i>\r\n\r\n"
            "2\r\n00:00:03,000 --> 00:00:04,000\r\nI think we should\r\n\r\n"
            "3\r\n00:00:04,200 --> 00:00:05,500\r\nleave right now.\r\n\r\n"
            "4\r\n00:00:06,000 --> 00:00:07,000\r\nOkay.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            bdir = d / "batches"
            eng.write_text(eng_srt, encoding="utf-8", newline="")

            res = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "2", "--out-dir", str(bdir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((bdir / "batch_01.txt").is_file())
            self.assertTrue((bdir / "batch_02.txt").is_file())
            b1 = (bdir / "batch_01.txt").read_text(encoding="utf-8")
            self.assertNotIn("Song", b1)
            self.assertIn("unfinished,merge_next", b1)

            res_single = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "2", "--batch-num", "2",
            )
            self.assertEqual(res_single.returncode, 0, res_single.stderr)
            self.assertIn("0004", res_single.stdout)
            self.assertNotIn("0002", res_single.stdout)


class ProtectedTermsAndAbbrevTests(unittest.TestCase):
    def test_no_show_specific_defaults_and_loaders(self):
        self.assertEqual(srt_tool.PROTECTED_PHRASES, ())
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "Demo.spec.md"
            spec.write_text(
                "# Đặc tả\n\n## Thuật ngữ & tên riêng quy ước\n\n"
                "- **Giữ nguyên:** `Pyramid Security`, `St. Simon`, `SCIF`.\n"
                "- `Deputy Chief` → `Phó trưởng trạm` / `sếp`\n",
                encoding="utf-8",
            )
            loaded = srt_tool.load_protected_phrases(spec_path=spec)
            self.assertIn("Pyramid Security", loaded)
            self.assertIn("St. Simon", loaded)
            self.assertIn("Phó trưởng trạm", loaded)
            self.assertNotIn("SCIF", loaded)

            fenced = d / "Fenced.spec.md"
            fenced.write_text(
                "```protected-terms\n# comment\nProject Bingham\nRed Lodge\n```\n",
                encoding="utf-8",
            )
            self.assertEqual(
                srt_tool.load_protected_phrases(spec_path=fenced),
                ("Project Bingham", "Red Lodge"),
            )

            terms = d / "terms.json"
            terms.write_text(json.dumps(["Northlake Defense", "SingleWord"]), encoding="utf-8")
            self.assertEqual(
                srt_tool.load_protected_phrases(terms_path=terms),
                ("Northlake Defense",),
            )

    def test_has_sentence_boundary_ignores_abbreviations(self):
        for false_pos in (
            "gặp nhau ở St. Simon lúc tối.",
            "gọi cho Dr. Lee ngay.",
            "hồ sơ của Mr. Price đây.",
            "đặc vụ U.S. CIA đang tới.",
            "bạn tôi là A. J. Cutter.",
        ):
            with self.subTest(text=false_pos):
                self.assertFalse(srt_tool.has_sentence_boundary(false_pos))

        for real_boundary in (
            "túi hồ sơ kia không? Trễ họp mất rồi.",
            "đi ngay thôi. Tôi đợi ngoài xe.",
            "thật sao! Đừng nói vậy chứ.",
        ):
            with self.subTest(text=real_boundary):
                self.assertTrue(srt_tool.has_sentence_boundary(real_boundary))

        blocks = [
            srt_tool.SrtBlock(1, 0, 1000, "Chúng ta gặp nhau ở"),
            srt_tool.SrtBlock(2, 1100, 3000, "nhà thờ St. Simon nhé."),
        ]
        self.assertEqual(srt_tool.find_dangling_pairs(blocks), [])


class MuxViAndCleanupTests(unittest.TestCase):
    def test_is_sdh_track_and_split_subtitle_tracks(self):
        info = {
            "tracks": [
                {"id": 0, "type": "video", "properties": {"language": "und"}},
                {"id": 1, "type": "audio", "properties": {"language": "eng"}},
                {"id": 2, "type": "subtitles", "properties": {"language": "eng", "track_name": ""}},
                {"id": 3, "type": "subtitles", "properties": {"language": "eng", "track_name": "SDH"}},
                {"id": 4, "type": "subtitles", "properties": {"language": "eng", "track_name": "English [CC]"}},
                {"id": 5, "type": "subtitles", "properties": {"language": "eng", "hearing_impaired_flag": True}},
                {"id": 6, "type": "subtitles", "properties": {"language": "eng", "track_name": "English (HI)"}},
                {"id": 7, "type": "subtitles", "properties": {"language": "eng", "track_name": "English Forced"}},
            ]
        }
        keep_ids, sdh_ids = mux_cleanup.split_subtitle_tracks(info)
        self.assertEqual(keep_ids, [2, 7])
        self.assertEqual(sdh_ids, [3, 4, 5, 6])

    def test_find_targets_requires_non_empty_vi_srt_and_dry_run_preserves_eng(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mkv_done = d / "ep01.mkv"
            mkv_done.write_bytes(b"fake")
            (d / "ep01.eng.srt").write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8")
            (d / "ep01.vi.srt").write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nChào.\r\n", encoding="utf-8")

            mkv_pending = d / "ep02.mkv"
            mkv_pending.write_bytes(b"fake")
            (d / "ep02.eng.srt").write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8")

            targets = mux_cleanup.find_targets(d, "*.mkv", recursive=False)
            self.assertEqual([t[0].name for t in targets], ["ep01.mkv"])

            fake_info = {"tracks": [{"id": 2, "type": "subtitles", "properties": {"language": "eng"}}]}
            with (
                mock.patch.object(mux_cleanup, "find_mkvmerge", return_value="mkvmerge"),
                mock.patch.object(mux_cleanup, "identify_mkv", return_value=fake_info),
                mock.patch.object(sys, "argv", [str(MUX_CLEANUP_PATH), "--src-dir", str(d), "--out-dir", str(d / "out"), "--dry-run"]),
                redirect_stdout(io.StringIO()),
            ):
                rc = mux_cleanup.main()
            self.assertEqual(rc, 0)
            self.assertTrue((d / "ep01.eng.srt").is_file())
            self.assertTrue((d / "ep02.eng.srt").is_file())
            self.assertFalse((d / "out").exists())

    @unittest.skipUnless(HAS_FFMPEG and HAS_MKVMERGE, "Cần ffmpeg & mkvmerge để test mux MKV thật")
    def test_real_mkv_deletes_eng_srt_strips_sdh_and_muxes_vi_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            out_dir = d / "mux"
            eng_srt = d / "sample.eng.srt"
            sdh_srt = d / "sample.sdh.srt"
            vi_srt = d / "sample.vi.srt"
            eng_srt.write_text("1\r\n00:00:00,200 --> 00:00:01,500\r\nWatch out!\r\n", encoding="utf-8", newline="")
            sdh_srt.write_text("1\r\n00:00:00,200 --> 00:00:01,500\r\n[ALARM]\r\n", encoding="utf-8", newline="")
            vi_srt.write_text("1\r\n00:00:00,200 --> 00:00:01,500\r\nCoi chừng!\r\n", encoding="utf-8", newline="")

            mkv = d / "sample.mkv"
            make_synthetic_mkv_with_subs(
                mkv,
                [
                    (eng_srt, "eng", "English", 0, 0),
                    (sdh_srt, "eng", "SDH", 1, 1),
                ],
            )
            sdh_srt.unlink()

            res = run_cli(
                MUX_CLEANUP_PATH,
                "--src-dir", str(d),
                "--out-dir", str(out_dir),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertFalse(eng_srt.exists(), "Phải xóa file .eng.srt sau khi xong")
            self.assertTrue(vi_srt.is_file(), "Phải giữ lại file .vi.srt")
            self.assertTrue(mkv.is_file(), "Phải giữ lại file .mkv gốc")

            out_mkv = out_dir / "sample.mkv"
            self.assertTrue(out_mkv.is_file())
            out_info = mux_cleanup.identify_mkv(shutil.which("mkvmerge"), out_mkv)
            keep_ids, sdh_ids = mux_cleanup.split_subtitle_tracks(out_info)
            self.assertEqual(sdh_ids, [], "Không được còn track SDH trong file đầu ra")
            subs = [t for t in out_info["tracks"] if t["type"] == "subtitles"]
            self.assertEqual(len(subs), 2)
            self.assertEqual(len(keep_ids), 2)
            eng_out = [t for t in subs if t["properties"].get("language") == "eng"]
            vie_out = [t for t in subs if t["properties"].get("language") == "vie"]
            self.assertEqual(len(eng_out), 1)
            self.assertFalse(eng_out[0]["properties"].get("default_track"))
            self.assertEqual(len(vie_out), 1)
            self.assertTrue(vie_out[0]["properties"].get("default_track"))
            self.assertEqual(vie_out[0]["properties"].get("track_name"), "Tiếng Việt")


class SyncProtectionTests(unittest.TestCase):
    def test_extract_srt_warns_on_nonzero_start_time(self):
        streams = [
            {
                "index": 2,
                "codec_name": "subrip",
                "start_time": "0.500000",
                "tags": {"language": "eng", "title": "English"},
                "disposition": {"default": 1, "forced": 0, "hearing_impaired": 0},
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            mkv = Path(tmp) / "ep.mkv"
            mkv.write_bytes(b"fake")
            out = Path(tmp) / "ep.eng.srt"
            args = argparse.Namespace(mkv=str(mkv), out=str(out), list=False)
            stderr = io.StringIO()

            def fake_run(cmd, **_kwargs):
                Path(cmd[-1]).write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8", newline="")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with (
                mock.patch.object(srt_tool, "probe_subtitle_streams", return_value=streams),
                mock.patch.object(srt_tool.shutil, "which", return_value="ffmpeg"),
                mock.patch.object(srt_tool.subprocess, "run", side_effect=fake_run),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                rc = srt_tool.cmd_extract_srt(args)
            self.assertEqual(rc, 0)
            self.assertIn("start_time=0.500000s", stderr.getvalue())

    def test_build_sync_guards_block_skips_overflow_and_warn_long_gap(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:02,000\r\nOne\r\n\r\n"
            "2\r\n00:00:02,200 --> 00:00:03,000\r\n<i>♪ Music ♪</i>\r\n\r\n"
            "3\r\n00:00:05,000 --> 00:00:06,000\r\nThree.\r\n\r\n"
            "4\r\n00:00:06,100 --> 00:00:07,000\r\nFour.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            out = d / "ep.vi.srt"
            eng.write_text(eng_srt, encoding="utf-8", newline="")

            # Skip dialogue block 3 -> fail
            skip_json = d / "skip.json"
            skip_json.write_text(json.dumps({
                "translations": {"2": "", "3": "Ba."},
                "merge": [{"blocks": [1, 4], "text": "Gộp lỗi."}],
            }), encoding="utf-8")
            r_skip = run_cli(SRT_TOOL_PATH, "build", str(eng), str(skip_json), str(out), "--auto-clean")
            self.assertEqual(r_skip.returncode, 1)
            self.assertIn("nhảy qua block thoại 3", r_skip.stderr)

            # Skip pure music block 2 -> allowed, and warns gap > 1500ms (2000->5000 = 3000ms)
            music_skip_json = d / "music_skip.json"
            music_skip_json.write_text(json.dumps({
                "translations": {"4": "Bốn."},
                "merge": [{"blocks": [1, 3], "text": "Một và ba."}],
            }), encoding="utf-8")
            r_ok = run_cli(SRT_TOOL_PATH, "build", str(eng), str(music_skip_json), str(out), "--auto-clean")
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
            self.assertIn("3000ms", r_ok.stderr)

            # Explicit times overflowing parent window -> fail
            overflow_json = d / "overflow.json"
            overflow_json.write_text(json.dumps({
                "translations": {"1": "Một.", "4": "Bốn."},
                "split": [{
                    "block": 3,
                    "parts": ["Ba A.", "Ba B."],
                    "times": [["00:00:05,000", "00:00:05,800"], ["00:00:05,900", "00:00:06,500"]],
                }],
            }), encoding="utf-8")
            r_ov = run_cli(SRT_TOOL_PATH, "build", str(eng), str(overflow_json), str(out), "--auto-clean")
            self.assertEqual(r_ov.returncode, 1)
            self.assertIn("vượt ngoài biên", r_ov.stderr)

            # Explicit times overlapping next block with --allow-time-overflow -> still rejected!
            r_ov2 = run_cli(
                SRT_TOOL_PATH, "build", str(eng), str(overflow_json), str(out),
                "--auto-clean", "--allow-time-overflow",
            )
            self.assertEqual(r_ov2.returncode, 1)
            self.assertIn("chồng lấn", r_ov2.stderr)

    def test_shift_offset_fps_and_clamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src = d / "ext.srt"
            dst = d / "shifted.srt"
            src.write_text(
                "1\r\n00:00:00,500 --> 00:00:02,000\r\nEarly.\r\n\r\n"
                "2\r\n00:00:40,000 --> 00:00:42,000\r\nLater.\r\n",
                encoding="utf-8",
                newline="",
            )
            r = run_cli(
                SRT_TOOL_PATH, "shift", str(src),
                "--from-fps", "25", "--to-fps", "24",
                "--offset-ms", "-1000", "--out", str(dst),
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            blocks, _, _ = srt_tool.read_srt(dst)
            self.assertEqual(blocks[0].start_ms, 0)
            self.assertEqual(blocks[0].end_ms, 1562)
            self.assertEqual(blocks[1].start_ms, round(40000 * 25 / 24) - 1000)

    def test_audit_detects_mid_episode_shift_drift_drop_and_duration_overflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            en_lines = []
            vi_shift_lines = []
            vi_drift_lines = []
            for i in range(24):
                s = 1000 + i * 5000
                e = s + 2000
                en_lines.append(f"{i+1}\r\n{srt_tool.fmt_ms(s)} --> {srt_tool.fmt_ms(e)}\r\nLine {i+1}.\r\n")
                # Same first and last block, but middle blocks shifted +2200ms (0 overlap, unambiguous nearest EN block!)
                off = 0 if i in (0, 23) else 2200
                vi_shift_lines.append(f"{i+1}\r\n{srt_tool.fmt_ms(s + off)} --> {srt_tool.fmt_ms(e + off)}\r\nCâu {i+1}.\r\n")
                # Progressive drift: 0ms at start up to +920ms at end
                dr = i * 40
                vi_drift_lines.append(f"{i+1}\r\n{srt_tool.fmt_ms(s + dr)} --> {srt_tool.fmt_ms(e + dr)}\r\nCâu {i+1}.\r\n")

            en = d / "ep.eng.srt"
            vi_shift = d / "shift.vi.srt"
            vi_drift = d / "drift.vi.srt"
            en.write_text("\r\n".join(en_lines) + "\r\n", encoding="utf-8", newline="")
            vi_shift.write_text("\r\n".join(vi_shift_lines) + "\r\n", encoding="utf-8", newline="")
            vi_drift.write_text("\r\n".join(vi_drift_lines) + "\r\n", encoding="utf-8", newline="")

            r_shift = run_cli(SRT_TOOL_PATH, "audit", str(vi_shift), "--orig", str(en), "--strict-sync")
            self.assertEqual(r_shift.returncode, 1, r_shift.stdout)
            self.assertIn("22 block gốc không có sub Việt", r_shift.stdout)
            self.assertIn("22 block Việt không trùng", r_shift.stdout)
            self.assertIn("+2200ms", r_shift.stdout)

            r_drift = run_cli(SRT_TOOL_PATH, "audit", str(vi_drift), "--orig", str(en), "--strict-sync")
            self.assertEqual(r_drift.returncode, 1, r_drift.stdout)
            self.assertIn("Nghi trôi dần timeline", r_drift.stdout)

            # Duration overflow check via mocked ffprobe info
            mkv = d / "ep.mkv"
            mkv.write_bytes(b"fake")
            args = argparse.Namespace(vi_srt=str(vi_shift), max_line=42, orig=None, mkv=str(mkv), strict_sync=False)
            stdout = io.StringIO()
            with (
                mock.patch.object(srt_tool, "probe_stream_sync_offsets", return_value=(60_000, 0, 0)),
                redirect_stdout(stdout),
            ):
                rc = srt_tool.cmd_audit(args)
            self.assertEqual(rc, 1)
            self.assertIn("Sub cuối vượt quá độ dài video", stdout.getvalue())

    def test_sync_check_detects_ok_shifted_and_drifting(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mkv = d / "ep.mkv"
            mkv.write_bytes(b"fake")
            srt = d / "ep.srt"
            # 6 dialogue blocks spaced across 0..600s
            starts = [10_000, 120_000, 240_000, 360_000, 480_000, 580_000]
            srt.write_text(
                "\r\n".join(
                    f"{i+1}\r\n{srt_tool.fmt_ms(s)} --> {srt_tool.fmt_ms(s + 3000)}\r\nTalk {i+1}.\r\n"
                    for i, s in enumerate(starts)
                ) + "\r\n",
                encoding="utf-8",
                newline="",
            )

            def run_sc(speech_windows_fn):
                stdout = io.StringIO()
                args = argparse.Namespace(
                    mkv=str(mkv), srt=str(srt), samples=6, window_sec=20,
                    max_offset=2500, step_ms=100, noise=-28, min_dur=0.1,
                    workers=1, method="silence", json=True,
                )

                def fake_silences(_ff, _m, ws, we, _n, _d):
                    # Convert target speech ranges inside [ws, we] into complement silences
                    sp = sorted(
                        (max(ws, a), min(we, b))
                        for a, b in speech_windows_fn()
                        if min(we, b) > max(ws, a)
                    )
                    sil = []
                    cur = ws
                    for a, b in sp:
                        if a > cur:
                            sil.append((cur, a, (a - cur) / 1000.0))
                        cur = max(cur, b)
                    if cur < we:
                        sil.append((cur, we, (we - cur) / 1000.0))
                    return sil

                with (
                    mock.patch.object(srt_tool.shutil, "which", return_value="ffmpeg"),
                    mock.patch.object(srt_tool, "probe_stream_sync_offsets", return_value=(620_000, 0, 0)),
                    mock.patch.object(srt_tool, "detect_silences", side_effect=fake_silences),
                    redirect_stdout(stdout),
                ):
                    rc = srt_tool.cmd_sync_check(args)
                return rc, json.loads(stdout.getvalue())

            rc_ok, data_ok = run_sc(lambda: [(s, s + 3000) for s in starts])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(data_ok["verdict"], "OK")
            self.assertEqual(data_ok["best_offset_ms"], 0)

            rc_sh, data_sh = run_sc(lambda: [(s + 1500, s + 4500) for s in starts])
            self.assertEqual(rc_sh, 1)
            self.assertEqual(data_sh["verdict"], "SHIFTED")
            self.assertEqual(data_sh["best_offset_ms"], 1500)

            # First half audio -1000ms, second half audio +1000ms -> drifting
            rc_dr, data_dr = run_sc(
                lambda: [(s + (-1000 if i < 3 else 1000), s + 3000 + (-1000 if i < 3 else 1000)) for i, s in enumerate(starts)]
            )
            self.assertEqual(rc_dr, 1)
            self.assertEqual(data_dr["verdict"], "DRIFTING")


class PronounAccuracyTests(unittest.TestCase):
    def test_pronoun_matrix_3layer_inheritance_and_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            show = d / "show.spec.md"
            season = d / "season.spec.md"
            ep = d / "E12.spec.md"

            show.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "MICHAEL": {"name": "Michael Price", "gender": "M", "age": 48},
                        "OLIVIA": {"name": "Olivia Siffre", "gender": "F", "age": 27},
                    },
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "default", "self": ["tôi"], "addr": ["cô"], "forbid": [["anh", "em"]]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            season.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {"TONI": {"name": "Toni Napier", "gender": "F", "age": 35}},
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "private", "self": ["tôi"], "addr": ["cô"], "forbid": [["anh", "em"]]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            ep.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "private", "from_block": 10, "to_block": 20, "self": ["anh"], "addr": ["em"], "forbid": [["tôi", "cô"]]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )

            matrix = srt_tool.load_pronoun_matrix(show, season, ep)
            self.assertEqual(set(matrix["characters"].keys()), {"MICHAEL", "OLIVIA", "TONI"})
            # Block 5 -> default show rule
            r5 = srt_tool.resolve_pronoun_rule(matrix, "MICHAEL", "OLIVIA", mode="default", block_idx=5)
            self.assertEqual(r5["self"], ["tôi"])
            # Block 5 private -> season rule
            r5p = srt_tool.resolve_pronoun_rule(matrix, "MICHAEL", "OLIVIA", mode="private", block_idx=5)
            self.assertEqual(r5p["self"], ["tôi"])
            # Block 15 private -> episode override rule!
            r15p = srt_tool.resolve_pronoun_rule(matrix, "MICHAEL", "OLIVIA", mode="private", block_idx=15)
            self.assertEqual(r15p["self"], ["anh"])

    def test_audit_pronouns_catches_forbid_drift_reply_mismatch_and_ignores_third_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "rules": [
                        {"from": "COLIN", "to": "BILL", "mode": "default", "self": ["tôi"], "addr": ["anh", "Bill"], "forbid": [["anh", "em"]]},
                        {"from": "COLIN", "to": "TONI", "mode": "default", "self": ["anh"], "addr": ["em"], "forbid": [["tôi", "cô"]]},
                        {"from": "TONI", "to": "JOANNE", "mode": "default", "self": ["tôi"], "addr": ["bà"], "forbid": ["anh"]},
                        {"from": "AMY", "to": "MICHAEL", "mode": "public", "self": ["tôi"], "addr": ["anh"], "forbid": [["em", "anh"]]},
                        {"from": "AMY", "to": "MICHAEL", "mode": "private", "self": ["em"], "addr": ["anh"], "forbid": [["tôi", "anh"]], "change_reason": "Người yêu khi ở riêng"},
                    ]
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            orig = d / "ep.eng.srt"
            orig.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,500\r\nI'm not leaving without her.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:05,000\r\n- What did you do?\r\n- He came to kill you.\r\n\r\n"
                "3\r\n00:00:06,000 --> 00:00:08,000\r\nHe knows you.\r\n\r\n"
                "4\r\n00:00:09,000 --> 00:00:11,000\r\nWait for me.\r\n\r\n"
                "5\r\n00:00:12,000 --> 00:00:14,000\r\nTell me now.\r\n",
                encoding="utf-8",
                newline="",
            )
            vi_bad = d / "bad.vi.srt"
            vi_bad.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,500\r\nAnh không đi nếu thiếu em.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:05,000\r\n- Em làm cái quái gì vậy?\r\n- Hắn tới đây giết anh.\r\n\r\n"
                "3\r\n00:00:06,000 --> 00:00:08,000\r\nAnh ấy biết anh mà.\r\n\r\n"
                "4\r\n00:00:09,000 --> 00:00:11,000\r\nTôi chờ anh đấy.\r\n\r\n"
                "5\r\n00:00:12,000 --> 00:00:14,000\r\nEm nói anh nghe đi.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap = d / "dialogue_map.json"
            dmap.write_text(json.dumps({
                "scenes": [
                    {"id": "S01", "start_block": 1, "end_block": 3, "mode": "default"},
                    {"id": "S02", "start_block": 4, "end_block": 4, "mode": "public"},
                    {"id": "S03", "start_block": 5, "end_block": 5, "mode": "private"},
                ],
                "lines": {
                    "1": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "2": {"scene": "S01", "from": "COLIN", "to": "TONI", "reply_from": "TONI", "reply_to": "JOANNE"},
                    "3": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "4": {"scene": "S02", "from": "AMY", "to": "MICHAEL"},
                    "5": {"scene": "S03", "from": "AMY", "to": "MICHAEL"},
                },
            }), encoding="utf-8")

            res = run_cli(
                SRT_TOOL_PATH, "audit", str(vi_bad),
                "--orig", str(orig),
                "--pronouns", str(dmap),
                "--spec", str(spec),
                "--strict-pronouns",
            )
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("Block 1", res.stdout)
            self.assertIn("COLIN→BILL", res.stdout)
            self.assertIn("TONI→JOANNE", res.stdout)
            # Third-person "Anh ấy biết em mà." must NOT be flagged!
            self.assertNotIn("Block 3", res.stdout)
            # Public/private modes valid -> blocks 4 & 5 must NOT be flagged!
            self.assertNotIn("Block 4", res.stdout)
            self.assertNotIn("Block 5", res.stdout)

            # Register drift inside the same scene (tôi/Bill vs tôi/anh)
            vi_drift = d / "drift_reg.vi.srt"
            vi_drift.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,500\r\nTôi không đi đâu, Bill.\r\n\r\n"
                "2\r\n00:00:06,000 --> 00:00:08,000\r\nTôi tin anh mà.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap_drift = d / "dmap_drift.json"
            dmap_drift.write_text(json.dumps({
                "scenes": [{"id": "S01", "mode": "default"}],
                "lines": {
                    "1": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "3": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                },
            }), encoding="utf-8")
            res_dr = run_cli(
                SRT_TOOL_PATH, "audit", str(vi_drift),
                "--orig", str(orig),
                "--pronouns", str(dmap_drift),
                "--spec", str(spec),
            )
            self.assertEqual(res_dr.returncode, 0, res_dr.stdout)
            self.assertIn("lẫn nhiều hệ xưng hô", res_dr.stdout)

    def test_batch_dump_scene_boundary_context_and_speaker_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            # 10 blocks: big gap 3000ms between block 7 and 8 (inside 75%..100% of --batch 8)
            rows = []
            t = 1000
            for idx in range(1, 11):
                if idx == 8:
                    t += 3000
                text = "<i>Who is there?</i>" if idx == 8 else f"Yes, sir line {idx}." if idx == 2 else f"Line {idx}."
                rows.append(f"{idx}\r\n{srt_tool.fmt_ms(t)} --> {srt_tool.fmt_ms(t + 1000)}\r\n{text}\r\n")
                t += 1100
            eng.write_text("\r\n".join(rows) + "\r\n", encoding="utf-8", newline="")

            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "rules": [{"from": "COLIN", "to": "NIKKI", "mode": "public", "self": ["tôi"], "addr": ["sếp"], "forbid": [["anh", "em"]]}]
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            dmap = d / "dialogue_map.json"
            dmap.write_text(json.dumps({
                "scenes": [{"id": "S01", "mode": "public"}, {"id": "S02", "mode": "default"}],
                "lines": {"2": {"scene": "S01", "from": "COLIN", "to": "NIKKI"}},
            }), encoding="utf-8")

            bdir = d / "batches"
            res = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "8", "--context", "2",
                "--dialogue-map", str(dmap), "--spec", str(spec),
                "--out-dir", str(bdir),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            b1 = (bdir / "batch_01.txt").read_text(encoding="utf-8")
            b2 = (bdir / "batch_02.txt").read_text(encoding="utf-8")
            # Scene boundary cut at block 7 instead of block 8!
            self.assertIn("blocks 1-7", b1)
            self.assertIn("# Active pronoun rules (LOCKED", b1)
            self.assertIn("xưng=tôi gọi=sếp", b1)
            self.assertIn("risk:title_cue", b1)
            # Batch 2 has 2 [CTX] lines from batch 1 (blocks 6 & 7) and flags italic_offscreen on block 8!
            self.assertIn("blocks 8-10", b2)
            self.assertIn("[CTX] 0006", b2)
            self.assertIn("[CTX] 0007", b2)
            self.assertIn("risk:italic_offscreen", b2)

    def test_extract_frames_sample_ratio_focus_pronouns_and_scenes(self):
        b1 = extract_frames.SubtitleBlock(1, "00:00:01.000", "Hello.", 1000, 3000)
        self.assertEqual(extract_frames.compute_sample_time(b1, 0.35), "00:00:01.700")
        self.assertEqual(extract_frames.compute_sample_time(b1, 0.0), "00:00:01.000")
        b_short = extract_frames.SubtitleBlock(2, "00:00:04.000", "Hi.", 4000, 4200)
        self.assertEqual(extract_frames.compute_sample_time(b_short, 0.35), "00:00:04.000")

        blocks = [
            extract_frames.SubtitleBlock(1, "00:00:01.000", "Hey.", 1000, 1500),
            extract_frames.SubtitleBlock(2, "00:00:01.600", "Yes, boss.", 1600, 2100),  # title_cue -> forced!
            extract_frames.SubtitleBlock(3, "00:00:02.200", "- Go!\n- Wait!", 2200, 2700),  # multi_speaker -> forced!
            extract_frames.SubtitleBlock(4, "00:00:05.000", "<i>Phone call.</i>", 5000, 6000),  # gap=2300ms -> scene 2 + italic
        ]
        chosen = extract_frames.select_smart_blocks(blocks, gap_threshold_ms=1500, dense_step=10, focus_pronouns=True)
        self.assertEqual([b.index for b in chosen], [1, 2, 3, 4])

        scenes = extract_frames.build_scenes(blocks, scene_gap_ms=2000)
        self.assertEqual(len(scenes), 2)
        self.assertEqual(scenes[0]["id"], "S01")
        self.assertEqual(scenes[0]["risk_blocks"], [2, 3])
        self.assertEqual(scenes[1]["id"], "S02")
        self.assertEqual(scenes[1]["risk_blocks"], [4])

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test --verify-scenes")
    def test_verify_scenes_creates_zoom_grid_and_preserves_overview(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sub = d / "ep.srt"
            sub.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,800\r\nHello.\r\n\r\n"
                "2\r\n00:00:01,000 --> 00:00:01,800\r\nYes, sir.\r\n\r\n"
                "3\r\n00:00:02,000 --> 00:00:02,800\r\n- Go.\n- Stay.\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sub, "eng", "English", 1, 0)])
            out_dir = d / "frames"

            r1 = run_cli(
                EXTRACT_FRAMES_PATH, str(mkv), str(sub),
                "--smart", "--focus-pronouns", "--grid", "2x2",
                "--out-dir", str(out_dir),
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertTrue((out_dir / "grid_0001_0003.jpg").is_file())

            r2 = run_cli(
                EXTRACT_FRAMES_PATH, str(mkv), str(sub),
                "--verify-scenes", "--out-dir", str(out_dir),
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue((out_dir / "grid_0001_0003.jpg").is_file(), "Phải giữ nguyên lưới overview")
            zooms = list(out_dir.glob("zoom_*.jpg"))
            self.assertEqual(len(zooms), 1)
            manifest = json.loads((out_dir / "frames_map.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["scenes"]), 1)
            self.assertEqual(manifest["scenes"][0]["risk_blocks"], [2, 3])
            self.assertTrue(any(s.get("verified") for s in manifest["sheets"]))


class GroupAAlgorithmsTests(unittest.TestCase):
    def test_a1_knuth_plass_avoids_splitting_compounds_and_dangling_words(self):
        # Đúng điểm giữa chuỗi rơi vào giữa cụm "ngoại giao" -> DP phải dời điểm ngắt ra ngoài
        s_comp = "Chúng tôi đang chuẩn bị hồ sơ ngoại giao rất quan trọng cho cuộc họp."
        br = srt_tool.knuth_plass_break_2lines(s_comp, max_line=42)
        lines = br.split("\n")
        self.assertEqual(len(lines), 2)
        for ln in lines:
            self.assertLessEqual(len(ln), 42)
        self.assertTrue(
            "ngoại giao" in lines[0] or "ngoại giao" in lines[1],
            f"Không được tách gãy 'ngoại giao': {br!r}",
        )

        # Không được để hư từ "của" đứng cuối dòng 1
        s_dang = "Tôi cần tìm toàn bộ tập hồ sơ bí mật của ông ấy trước tối nay."
        br2 = srt_tool.knuth_plass_break_2lines(s_dang, max_line=42)
        l1, l2 = br2.split("\n")
        self.assertLessEqual(len(l1), 42)
        self.assertLessEqual(len(l2), 42)
        self.assertNotEqual(l1.split()[-1].lower(), "của", f"Không được rớt hư từ cuối dòng 1: {br2!r}")

        # Cụm bảo vệ tùy chỉnh từ --compound-dict
        with tempfile.TemporaryDirectory() as tmp:
            cd = Path(tmp) / "compounds.json"
            cd.write_text(json.dumps(["mật lệnh đặc biệt"]), encoding="utf-8")
            extra = srt_tool.load_extra_compounds(cd)
            s_extra = "Họ vừa nhận được bản mật lệnh đặc biệt gửi từ trụ sở lúc sáng."
            br3 = srt_tool.knuth_plass_break_2lines(s_extra, max_line=42, extra_compounds=extra)
            p1, p2 = br3.split("\n")
            self.assertTrue("mật lệnh đặc biệt" in p1 or "mật lệnh đặc biệt" in p2, repr(br3))

        # Ưu tiên kim tự tháp ngược (len(L1) <= len(L2)) khi không có dấu câu/từ ghép cản trở
        s_pyr = "Hôm nay trời mát mẻ dễ chịu thực sự thích hợp đi dạo quanh hồ"
        br4 = srt_tool.knuth_plass_break_2lines(s_pyr, max_line=42)
        a1, a2 = br4.split("\n")
        self.assertLessEqual(len(a1), len(a2) + 3, f"Không ưu tiên bottom-heavy: {br4!r}")

    def test_a2_glossary_loader_and_submqm_qc(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            show = d / "show.spec.md"
            ep = d / "E01.spec.md"
            show.write_text(
                "## Thuật ngữ & tên riêng quy ước\n"
                "- `Deputy Chief` → `Phó trưởng trạm` / `sếp`\n\n"
                "```glossary\n"
                + json.dumps({
                    "terms": {"asset": ["nguồn tin", "cộng sự"]},
                    "typos": {"Colin's": "Colin"},
                }, ensure_ascii=False)
                + "\n```\n",
                encoding="utf-8",
            )
            ep.write_text(
                "```glossary\n"
                + json.dumps({"terms": {"asset": ["nội gián"]}}, ensure_ascii=False)
                + "\n```\n",
                encoding="utf-8",
            )
            terms, typos = srt_tool.load_glossary_and_typos(show, None, ep)
            self.assertEqual(terms["Deputy Chief"], ["Phó trưởng trạm", "sếp"])
            self.assertEqual(terms["asset"], ["nội gián"])
            self.assertEqual(typos["Colin's"], "Colin")

            orig = d / "ep.eng.srt"
            orig.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nWe lost the asset tonight.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:03,600\r\nStop right there immediately.\r\n\r\n"
                "3\r\n00:00:05,000 --> 00:00:07,000\r\nCall me.\r\n\r\n"
                "4\r\n00:00:08,000 --> 00:00:10,000\r\nLeave it.\r\n",
                encoding="utf-8",
                newline="",
            )
            vi = d / "ep.vi.srt"
            vi.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nChúng ta mất người của Colin's rồi.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:03,600\r\nDừng ngay lập tức lại đây!\r\n\r\n"
                "3\r\n00:00:05,000 --> 00:00:07,000\r\nĐó là lý do tại sao tôi tới.\r\n\r\n"
                "4\r\n00:00:08,000 --> 00:00:10,000\r\nWe should leave right now.\r\n",
                encoding="utf-8",
                newline="",
            )
            qc_out = d / "qc_flags.json"
            res = run_cli(
                SRT_TOOL_PATH, "qc", str(vi),
                "--orig", str(orig),
                "--spec", str(show),
                "--ep-spec", str(ep),
                "--out", str(qc_out),
                "--json",
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(qc_out.read_text(encoding="utf-8"))
            self.assertEqual(data["flagged_blocks"], 4)
            counts = data["counts"]
            self.assertGreaterEqual(counts.get("GLOSSARY_MISS", 0), 1)
            self.assertGreaterEqual(counts.get("TYPO_SOURCE", 0), 1)
            self.assertGreaterEqual(counts.get("HIGH_CPS", 0), 1)
            self.assertGreaterEqual(counts.get("TOO_SHORT", 0), 1)
            self.assertGreaterEqual(counts.get("CALQUE_STYLE", 0), 1)
            self.assertGreaterEqual(counts.get("ASCII_LEAK", 0), 1)

    def test_a3_shot_snapping_and_extract_frames_cuts(self):
        # 23.976fps => 1 frame ~41.7ms, 2 frame ~83ms, 11 frame ~459ms
        blocks = [
            srt_tool.SrtBlock(1, 1200, 2900, "Câu một."),
            srt_tool.SrtBlock(2, 2940, 4800, "Câu hai."),  # gap = 40ms < 2f (83ms)
            srt_tool.SrtBlock(3, 5200, 6800, "Câu ba."),   # cách cut 5000ms = 200ms (trong 1..11f)
        ]
        cuts = [1000, 3000, 5000]
        snapped, n_snap, n_gap = srt_tool.snap_blocks_to_shots(
            blocks, cuts, fps=23.976, snap_shots=True, snap_2frame=True
        )
        self.assertGreaterEqual(n_snap, 1)
        self.assertGreaterEqual(n_gap, 1)
        # B1 start snapped to cut 1000ms; B3 start snapped to cut 5000ms
        self.assertEqual(snapped[0].start_ms, 1000)
        self.assertEqual(snapped[2].start_ms, 5000)
        # No overlaps and gap B1->B2 >= 2 frame (83ms)
        self.assertGreaterEqual(snapped[1].start_ms - snapped[0].end_ms, 83)
        self.assertGreaterEqual(snapped[2].start_ms - snapped[1].end_ms, 83)

        # extract_frames respects shot_cuts_ms even when gap_ms == 100ms
        ef_blocks = [
            extract_frames.SubtitleBlock(1, "00:00:01.000", "A.", 1000, 1500),
            extract_frames.SubtitleBlock(2, "00:00:01.600", "B.", 1600, 2100),  # gap 100ms, cut at 1550
            extract_frames.SubtitleBlock(3, "00:00:02.200", "C.", 2200, 2700),
        ]
        scenes = extract_frames.build_scenes(ef_blocks, scene_gap_ms=2000, shot_cuts_ms=[1550])
        self.assertEqual(len(scenes), 2)
        chosen = extract_frames.select_smart_blocks(
            ef_blocks, gap_threshold_ms=1500, dense_step=10, shot_cuts_ms=[1550]
        )
        self.assertEqual([b.index for b in chosen], [1, 2])

    def test_a4_onset_envelope_cross_correlation_peaks_at_true_offset(self):
        import array as _array
        import math as _math

        sr = 8000
        dur_s = 12
        pcm = _array.array("h", [0] * (sr * dur_s))
        # Đặt các xung tiếng nói 1kHz (trong dải 300-3400Hz) bắt đầu ở 2.6s, 5.6s, 8.6s
        true_starts_ms = [2600, 5600, 8600]
        for st_ms in true_starts_ms:
            start_i = int(st_ms * sr / 1000)
            for j in range(int(0.8 * sr)):
                if start_i + j < len(pcm):
                    pcm[start_i + j] = int(12000 * _math.sin(2.0 * _math.pi * 1000.0 * j / sr))
        env = srt_tool.compute_onset_envelope(pcm.tobytes(), sample_rate=sr, frame_ms=20)
        self.assertGreater(len(env), 100)

        # Case 1: phụ đề khớp đúng (+0ms)
        sub_ok = [srt_tool.SrtBlock(i + 1, st, st + 800, "Hi.") for i, st in enumerate(true_starts_ms)]
        offs = list(range(-1200, 1201, 100))
        best_ok = max(offs, key=lambda o: srt_tool.score_onset_offset(sub_ok, env, o, 0, dur_s * 1000)[0])
        self.assertLessEqual(abs(best_ok), 100, f"Offset khớp đúng phải ~0ms, nhận {best_ok}ms")

        # Case 2: phụ đề sớm hơn tiếng 600ms -> best offset phải ~+600ms
        sub_early = [srt_tool.SrtBlock(i + 1, st - 600, st + 200, "Hi.") for i, st in enumerate(true_starts_ms)]
        best_early = max(offs, key=lambda o: srt_tool.score_onset_offset(sub_early, env, o, 0, dur_s * 1000)[0])
        self.assertLessEqual(abs(best_early - 600), 100, f"Mong đợi ~+600ms, nhận {best_early}ms")

    def test_a5_memory_update_and_batch_dump_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mem = d / "memory.json"
            vi = d / "ep.vi.srt"
            vi.write_text(
                "1\r\n00:00:01,000 --> 00:00:03,000\r\nTôi không tin chuyện này đâu.\r\n\r\n"
                "2\r\n00:00:04,000 --> 00:00:06,000\r\nĐi thôi, đừng đứng đó nữa.\r\n\r\n"
                "3\r\n00:00:07,000 --> 00:00:09,000\r\nCứ giao việc này cho tôi.\r\n\r\n"
                "4\r\n00:00:10,000 --> 00:00:12,000\r\nĐã rõ, sẽ không có sai sót.\r\n",
                encoding="utf-8",
                newline="",
            )
            orig = d / "ep.eng.srt"
            orig.write_text(
                "1\r\n00:00:01,000 --> 00:00:03,000\r\nI don't buy this.\r\n\r\n"
                "2\r\n00:00:04,000 --> 00:00:06,000\r\nLet's go, don't stand there.\r\n\r\n"
                "3\r\n00:00:07,000 --> 00:00:09,000\r\nLeave it to me.\r\n\r\n"
                "4\r\n00:00:10,000 --> 00:00:12,000\r\nCopy, no mistakes.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap = d / "dialogue_map.json"
            dmap.write_text(json.dumps({
                "scenes": [{"id": "S01", "mode": "default"}],
                "lines": {
                    "1": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "2": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "3": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                    "4": {"scene": "S01", "from": "COLIN", "to": "BILL"},
                },
            }), encoding="utf-8")

            r_mem = run_cli(
                SRT_TOOL_PATH, "memory-update", str(mem),
                "--summary", "Colin và Bill vừa thoát khỏi vụ phục kích.",
                "--vi-srt", str(vi),
                "--orig", str(orig),
                "--dialogue-map", str(dmap),
                "--terms-added", "Red Vault,Darkline",
                "--max-samples", "2",
            )
            self.assertEqual(r_mem.returncode, 0, r_mem.stderr)
            mdata = json.loads(mem.read_text(encoding="utf-8"))
            self.assertEqual(mdata["episode_count"], 1)
            self.assertIn("phục kích", mdata["recent_summary"])
            self.assertEqual(len(mdata["last_lines"]), 4)
            self.assertEqual(len(mdata["style_samples"]["COLIN"]), 2)
            self.assertEqual(mdata["terms_delta"], ["Red Vault", "Darkline"])

            r_bd = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(orig),
                "--batch", "10", "--batch-num", "1", "--memory", str(mem),
            )
            self.assertEqual(r_bd.returncode, 0, r_bd.stderr)
            self.assertIn("# Discourse Memory (TTA):", r_bd.stdout)
            self.assertIn("phục kích", r_bd.stdout)


class StrictPronounLockTests(unittest.TestCase):
    def test_unjustified_change_blocked_and_reasoned_change_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            show = d / "show.spec.md"
            ep_bad = d / "E01.bad.spec.md"
            ep_ok = d / "E01.ok.spec.md"
            show.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "MICHAEL": {"name": "Michael Price", "gender": "M", "age": 48, "appearance": "vest xám", "aliases": ["Price"]},
                        "OLIVIA": {"name": "Olivia Siffre", "gender": "F", "age": 27, "disguises": "áo phục vụ"},
                    },
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "default", "self": ["tôi"], "addr": ["cô"], "forbid": [["anh", "em"]]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            ep_bad.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "private", "from_block": 10, "to_block": 20, "self": ["anh"], "addr": ["em"], "forbid": [["tôi", "cô"]]},
                    ]
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            ep_ok.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "rules": [
                        {
                            "from": "MICHAEL", "to": "OLIVIA", "mode": "private",
                            "from_block": 10, "to_block": 20,
                            "self": ["anh"], "addr": ["em"], "forbid": [["tôi", "cô"]],
                            "change_reason": "Đã tỏ tình và yêu nhau ở tập này",
                            "trigger_block": 10,
                        },
                    ]
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            m_bad = srt_tool.load_pronoun_matrix(show, None, ep_bad)
            self.assertEqual(len(m_bad["unjustified_changes"]), 1)
            self.assertIn("change_reason", m_bad["unjustified_changes"][0])

            m_ok = srt_tool.load_pronoun_matrix(show, None, ep_ok)
            self.assertEqual(m_ok["unjustified_changes"], [])
            self.assertEqual(m_ok["characters"]["MICHAEL"]["appearance"], "vest xám")
            self.assertEqual(m_ok["characters"]["OLIVIA"]["disguises"], "áo phục vụ")

    def test_strict_audit_catches_unexpected_cross_scene_unknown_cast_unmapped_low_conf(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "COLIN": {"name": "Colin Glass", "gender": "M", "age": 46},
                        "BILL": {"name": "Bill Goodman", "gender": "M", "age": 42},
                        "JOANNE": {"name": "Joanne Kerkering", "gender": "F", "age": 62},
                        "TONI": {"name": "Toni Napier", "gender": "F", "age": 35},
                    },
                    "rules": [
                        {"from": "COLIN", "to": "BILL", "mode": "default", "self": ["tôi"], "addr": ["anh", "Bill"], "forbid": [["anh", "em"]]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            orig = d / "ep.eng.srt"
            orig.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,500\r\nLook at Kerkering, Bill.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:04,500\r\nDon't rush him.\r\n\r\n"
                "3\r\n00:00:10,000 --> 00:00:12,000\r\nI trust you.\r\n\r\n"
                "4\r\n00:00:13,000 --> 00:00:15,000\r\nI hear you.\r\n\r\n"
                "5\r\n00:00:16,000 --> 00:00:18,000\r\nWait.\r\n\r\n"
                "6\r\n00:00:19,000 --> 00:00:21,000\r\nOkay.\r\n\r\n"
                "7\r\n00:00:22,000 --> 00:00:24,000\r\nCopy.\r\n",
                encoding="utf-8",
                newline="",
            )
            vi = d / "ep.vi.srt"
            vi.write_text(
                # Block 1: hợp lệ — "bà Kerkering" (tên người khác), "chú ý" (từ ghép), trích dẫn "cậu" đều phải bỏ qua!
                "1\r\n00:00:01,000 --> 00:00:02,500\r\nTôi để ý bà Kerkering, chú ý nhé Bill. Hắn nói \"tao đi\".\r\n\r\n"
                # Block 2: đại từ ngoài whitelist ("ông") -> phải bắt!
                "2\r\n00:00:03,000 --> 00:00:04,500\r\nTôi không tin ông nữa.\r\n\r\n"
                # Block 3: cảnh S02 dùng tôi/anh (khác với tôi/Bill ở Block 1 cảnh S01 -> trôi xuyên cảnh!)
                "3\r\n00:00:10,000 --> 00:00:12,000\r\nTôi tin anh.\r\n\r\n"
                # Block 4: nhân vật sai chính tả COLLIN -> unknown_char!
                "4\r\n00:00:13,000 --> 00:00:15,000\r\nTôi nghe thấy.\r\n\r\n"
                # Block 5: TONI không nằm trong present=[COLIN, BILL] (không gắn offscreen/channel) -> cast_mismatch!
                "5\r\n00:00:16,000 --> 00:00:18,000\r\nChờ đã.\r\n\r\n"
                # Block 6: TONI gọi điện (channel="phone") -> hợp lệ!
                "6\r\n00:00:19,000 --> 00:00:21,000\r\nĐược rồi.\r\n\r\n"
                # Block 7: bỏ trống không map trong dialogue_map -> unmapped!
                "7\r\n00:00:22,000 --> 00:00:24,000\r\nRõ rồi.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap = d / "dialogue_map.json"
            dmap.write_text(json.dumps({
                "scenes": [
                    {"id": "S01", "mode": "default", "present": ["COLIN", "BILL"]},
                    {"id": "S02", "mode": "default", "present": ["COLIN", "BILL"]},
                ],
                "lines": {
                    "1": {"scene": "S01", "from": "COLIN", "to": "BILL", "confidence": "high", "evidence": "zoom_01.jpg"},
                    "2": {"scene": "S01", "from": "COLIN", "to": "BILL", "confidence": "high"},
                    "3": {"scene": "S02", "from": "COLIN", "to": "BILL", "confidence": "low"},
                    "4": {"scene": "S02", "from": "COLLIN", "to": "BILL", "confidence": "high"},
                    "5": {"scene": "S02", "from": "TONI", "to": "BILL", "confidence": "high"},
                    "6": {"scene": "S02", "from": "TONI", "to": "BILL", "confidence": "high", "channel": "phone"},
                },
            }), encoding="utf-8")

            res = run_cli(
                SRT_TOOL_PATH, "audit", str(vi),
                "--orig", str(orig),
                "--pronouns", str(dmap),
                "--spec", str(spec),
                "--strict-pronouns",
            )
            self.assertEqual(res.returncode, 1, res.stdout)
            out = res.stdout
            self.assertNotIn("Block 1 (", out)
            self.assertNotIn("Block 6 (", out)
            self.assertIn("đại từ ngoài hệ đã khóa (ông", out)
            self.assertIn("Trôi xưng hô xuyên cảnh toàn tập", out)
            self.assertIn("chưa khai báo trong pronoun-matrix", out)
            self.assertIn("không nằm trong present=", out)
            self.assertIn("Độ phủ dialogue_map chưa đủ 100%: 6/7", out)
            self.assertIn("confidence low/pending", out)

    def test_init_dialogue_map_vocative_and_batch_dump_strict_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "COLIN": {"name": "Colin Glass", "gender": "M", "age": 46, "appearance": "áo da đen", "aliases": ["Glass"]},
                        "BILL": {"name": "Bill Goodman", "gender": "M", "age": 42, "appearance": "vest xanh"},
                    },
                    "rules": [
                        {"from": "COLIN", "to": "BILL", "mode": "default", "self": ["tôi"], "addr": ["anh", "Bill"]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            eng = d / "ep.eng.srt"
            eng.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,000\r\n<i>♪ Intro ♪</i>\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:04,500\r\nWell, wait.\r\n\r\n"
                "3\r\n00:00:04,700 --> 00:00:06,000\r\nListen to me, Bill.\r\n\r\n"
                "4\r\n00:00:10,000 --> 00:00:12,000\r\n- Glass!\r\n- Right here.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap_p = d / "dialogue_map.json"
            r_init = run_cli(
                SRT_TOOL_PATH, "init-dialogue-map", str(eng),
                "--spec", str(spec), "--out", str(dmap_p),
            )
            self.assertEqual(r_init.returncode, 0, r_init.stderr)
            dm = json.loads(dmap_p.read_text(encoding="utf-8"))
            self.assertEqual(list(dm["lines"].keys()), ["2", "3", "4"])
            self.assertEqual(dm["lines"]["2"]["confidence"], "pending")
            self.assertNotIn("vocative_cue", dm["lines"]["2"].get("risks", []))
            self.assertIn("vocative_cue", dm["lines"]["3"].get("risks", []))
            self.assertEqual(dm["lines"]["3"]["name_hits"], ["BILL"])
            self.assertEqual(dm["lines"]["4"]["name_hits"], ["COLIN"])
            self.assertTrue(dm["lines"]["4"]["multi_speaker"])

            # batch-dump --strict-map phải từ chối khi còn pending
            r_fail = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "10", "--batch-num", "1",
                "--dialogue-map", str(dmap_p), "--spec", str(spec), "--strict-map",
            )
            self.assertEqual(r_fail.returncode, 1)
            self.assertIn("--strict-map", r_fail.stderr)

            # Khóa xong 3 dòng với confidence="high" -> pass + in visual anchors & LOCKED header
            dm["lines"]["2"].update({"from": "COLIN", "to": "BILL", "confidence": "high"})
            dm["lines"]["3"].update({"from": "COLIN", "to": "BILL", "confidence": "high"})
            dm["lines"]["4"].update({"from": "BILL", "to": "COLIN", "reply_from": "COLIN", "reply_to": "BILL", "confidence": "high"})
            dmap_p.write_text(json.dumps(dm, ensure_ascii=False), encoding="utf-8")

            r_ok = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "10", "--batch-num", "1",
                "--dialogue-map", str(dmap_p), "--spec", str(spec), "--strict-map",
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertIn("# Character visual anchors:", r_ok.stdout)
            self.assertIn("áo da đen", r_ok.stdout)
            self.assertIn("LOCKED", r_ok.stdout)

    def test_extract_frames_vocative_and_scene_turn2_capture(self):
        blocks = [
            extract_frames.SubtitleBlock(1, "00:00:01.000", "Hello.", 1000, 1500),
            extract_frames.SubtitleBlock(2, "00:00:01.600", "Well, okay.", 1600, 2100),  # turn #2 -> reverse-shot forced!
            extract_frames.SubtitleBlock(3, "00:00:02.200", "Sure thing.", 2200, 2700),
            extract_frames.SubtitleBlock(4, "00:00:02.800", "Just checking.", 2800, 3300),
            extract_frames.SubtitleBlock(5, "00:00:03.400", "Wait a second, Colin.", 3400, 4000),  # vocative_cue -> forced!
        ]
        chosen = extract_frames.select_smart_blocks(
            blocks, gap_threshold_ms=1500, dense_step=10, focus_pronouns=True
        )
        self.assertEqual([b.index for b in chosen], [1, 2, 5])
        self.assertNotIn("vocative_cue", extract_frames.detect_block_pronoun_risks("Well, okay."))
        self.assertIn("vocative_cue", extract_frames.detect_block_pronoun_risks("Wait a second, Colin."))


class SdhToEngTests(unittest.TestCase):
    def test_choose_stream_prefers_clean_and_falls_back_to_sdh(self):
        clean_and_sdh = [
            make_stream(2, title="SDH", hearing_impaired=1),
            make_stream(3, title="English"),
        ]
        chosen, kind = sdh_to_eng.choose_stream(clean_and_sdh)
        self.assertEqual((chosen["index"], kind), (3, "clean"))

        sdh_only = [
            make_stream(2, title="Forced", forced=1),
            make_stream(3, title="SDH"),
        ]
        chosen2, kind2 = sdh_to_eng.choose_stream(sdh_only)
        self.assertEqual((chosen2["index"], kind2), (3, "sdh"))

        none_valid = [make_stream(2, codec="hdmv_pgs_subtitle", title="SDH")]
        self.assertEqual(sdh_to_eng.choose_stream(none_valid), (None, "none"))

    def test_clean_sdh_blocks_strips_cues_labels_music_and_preserves_dialogue(self):
        blocks = [
            srt_tool.SrtBlock(1, 0, 1000, "[SIREN WAILING]"),
            srt_tool.SrtBlock(2, 1100, 2500, "BASH: (panting) Hold still!\nMAGS: I'm coming!"),
            srt_tool.SrtBlock(3, 2600, 3500, "<i>[on radio]</i>\nDR. BISHOP: Stat!"),
            srt_tool.SrtBlock(4, 3600, 4500, "♪ Sad song ♪"),
            srt_tool.SrtBlock(5, 4600, 5500, "- Fine.\n- (sighs)"),
            srt_tool.SrtBlock(6, 5600, 6500, "Time: 8:30 (really?)"),
            srt_tool.SrtBlock(7, 6600, 7500, "Captioning sponsored by FOX"),
            srt_tool.SrtBlock(8, 7600, 8500, "[Amou]: Not a second earlier."),
            srt_tool.SrtBlock(9, 8600, 9500, "(indistinct speaking\nover PA system)"),
            srt_tool.SrtBlock(10, 9600, 10500, "<i>(Bashir): Hi, Amira.</i>"),
            srt_tool.SrtBlock(11, 10600, 11500, "- Two hours to myself,\nthat's all I wanted."),
        ]
        cleaned, stats = sdh_to_eng.clean_sdh_blocks(blocks)
        self.assertEqual([b.text for b in cleaned], [
            "- Hold still!\n- I'm coming!",
            "Stat!",
            "Fine.",
            "Time: 8:30 (really?)",
            "Not a second earlier.",
            "<i>Hi, Amira.</i>",
            "Two hours to myself,\nthat's all I wanted.",
        ])
        self.assertEqual(stats["dropped_empty_or_sdh"], 2)
        self.assertEqual(stats["dropped_music"], 1)
        self.assertEqual(stats["dropped_credits"], 1)
        self.assertGreaterEqual(stats["removed_labels"], 5)

    def test_cleanup_sdh_respects_require_vi(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            s1 = d / "ep01.sdh.srt"
            s2 = d / "ep02.sdh.srt"
            s1.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\n[hi]\r\n", encoding="utf-8")
            s2.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\n[hi]\r\n", encoding="utf-8")
            (d / "ep01.vi.srt").write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nChào.\r\n", encoding="utf-8")

            res = run_cli(SDH_TO_ENG_PATH, "--cleanup-sdh", "--require-vi", str(d))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(s1.exists())
            self.assertTrue(s2.exists())

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test fallback SDH -> ENG thật")
    def test_real_mkv_sdh_fallback_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sdh = d / "src.srt"
            sdh.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,800\r\n[ALARM]\r\n\r\n"
                "2\r\n00:00:01,000 --> 00:00:02,000\r\nBASH: (sighs) We got him.\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sdh, "eng", "SDH", 1, 1)])
            res = run_cli(SDH_TO_ENG_PATH, str(mkv))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            eng_out = d / "ep.eng.srt"
            sdh_tmp = d / "ep.sdh.srt"
            self.assertTrue(eng_out.is_file())
            self.assertTrue(sdh_tmp.is_file())
            self.assertIn("We got him.", eng_out.read_text(encoding="utf-8"))
            self.assertNotIn("ALARM", eng_out.read_text(encoding="utf-8"))
            self.assertNotIn("BASH:", eng_out.read_text(encoding="utf-8"))

            res_del = run_cli(SDH_TO_ENG_PATH, "--cleanup-sdh", str(d))
            self.assertEqual(res_del.returncode, 0)
            self.assertFalse(sdh_tmp.exists())

    @unittest.skipUnless(HAS_FFMPEG, "Cần ffmpeg để test extract-srt --fallback-sdh")
    def test_extract_srt_fallback_sdh_flag_invokes_sdh_to_eng(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sdh = d / "src.srt"
            sdh.write_text(
                "1\r\n00:00:00,200 --> 00:00:00,800\r\n[DOOR SLAMS]\r\n\r\n"
                "2\r\n00:00:01,000 --> 00:00:02,000\r\nCOLIN: (sighs) Stay back.\r\n",
                encoding="utf-8",
                newline="",
            )
            mkv = d / "ep.mkv"
            make_synthetic_mkv_with_subs(mkv, [(sdh, "eng", "English SDH", 1, 1)])
            out_dir = d / "out"
            out_eng = out_dir / "ep.eng.srt"

            r_strict = run_cli(SRT_TOOL_PATH, "extract-srt", str(mkv), "--out", str(out_eng))
            self.assertEqual(r_strict.returncode, 1)
            self.assertIn("--fallback-sdh", r_strict.stderr)
            self.assertFalse(out_eng.exists())

            r_fb = run_cli(SRT_TOOL_PATH, "extract-srt", str(mkv), "--out", str(out_eng), "--fallback-sdh")
            self.assertEqual(r_fb.returncode, 0, r_fb.stdout + r_fb.stderr)
            self.assertTrue(out_eng.is_file())
            self.assertFalse((out_dir / "ep.sdh.srt").exists())
            blocks, _, _ = srt_tool.read_srt(out_eng)
            self.assertEqual([b.text for b in blocks], ["Stay back."])


class OptimizationRegressionTests(unittest.TestCase):
    def test_pronoun_match_skips_quoted_compounds_and_allows_real_verbs(self):
        # Không bắt nhầm trong trích dẫn, từ ghép ngôn ngữ/quốc gia, số nhiều hoặc chức danh
        self.assertFalse(srt_tool._match_pronoun_term("anh", "Tôi nói tiếng Anh và đến nước Anh."))
        self.assertFalse(srt_tool._match_pronoun_term("anh", 'Hắn bảo "anh yêu em".'))
        self.assertFalse(srt_tool._match_pronoun_term("tôi", "Chúng tôi đồng ý."))
        self.assertFalse(srt_tool._match_pronoun_term("bác", "Bác sĩ đang tới."))
        self.assertFalse(srt_tool._match_pronoun_term("chú", "Chú ý nghe nhé."))
        # Không được nuốt đại từ thật đi trước động từ thông thường
        self.assertTrue(srt_tool._match_pronoun_term("anh", "Anh học ở đâu?"))
        self.assertTrue(srt_tool._match_pronoun_term("anh", "Anh bỏ chạy à?"))
        self.assertTrue(srt_tool._match_pronoun_term("cô", "Cô dẫn tôi đi nhé."))

    def test_wrap_collapses_double_spaces_and_compound_dict_cli(self):
        self.assertEqual(
            srt_tool.wrap_single_text("Tôi  đã  bảo  anh\nđừng  gọi  nữa.", max_line=42),
            "Tôi đã bảo anh đừng gọi nữa.",
        )
        wrapped = srt_tool.wrap_single_text(
            "Họ  vừa  nhận  được  bản  mật  lệnh  đặc  biệt  gửi  từ  trụ  sở  lúc  sáng.",
            max_line=42,
            extra_compounds=("mật lệnh đặc biệt",),
        )
        self.assertNotIn("  ", wrapped)
        self.assertNotIn(" \n", wrapped)

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            cd = d / "compounds.json"
            cd.write_text(json.dumps(["mật lệnh đặc biệt"]), encoding="utf-8")
            srt = d / "in.srt"
            out = d / "out.srt"
            srt.write_text(
                "1\r\n00:00:01,000 --> 00:00:04,000\r\n"
                "Họ vừa nhận được bản mật lệnh đặc biệt gửi từ trụ sở lúc sáng.\r\n",
                encoding="utf-8",
                newline="",
            )
            res = run_cli(
                SRT_TOOL_PATH, "wrap", str(srt),
                "--compound-dict", str(cd), "--out", str(out),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = srt_tool.read_srt(out)[0][0].text.split("\n")
            self.assertTrue("mật lệnh đặc biệt" in lines[0] or "mật lệnh đặc biệt" in lines[1], lines)

    def test_batch_dump_multi_speaker_strict_map_and_mid_batch_rule_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "MICHAEL": {"name": "Michael", "gender": "M", "age": 45},
                        "OLIVIA": {"name": "Olivia", "gender": "F", "age": 28},
                    },
                    "rules": [
                        {"from": "MICHAEL", "to": "OLIVIA", "mode": "default", "self": ["tôi"], "addr": ["cô"]},
                        {
                            "from": "MICHAEL", "to": "OLIVIA", "mode": "private",
                            "from_block": 2, "to_block": 3,
                            "self": ["anh"], "addr": ["em"],
                            "change_reason": "Tỏ tình",
                        },
                        {"from": "OLIVIA", "to": "MICHAEL", "mode": "default", "self": ["tôi"], "addr": ["anh"]},
                    ],
                }, ensure_ascii=False) + "\n```\n",
                encoding="utf-8",
            )
            eng = d / "ep.eng.srt"
            eng.write_text(
                "1\r\n00:00:01,000 --> 00:00:02,000\r\nHello.\r\n\r\n"
                "2\r\n00:00:03,000 --> 00:00:04,500\r\n- Wait.\r\n- I'm here.\r\n",
                encoding="utf-8",
                newline="",
            )
            dmap_p = d / "dialogue_map.json"
            dmap = {
                "scenes": [{"id": "S01", "mode": "private"}],
                "lines": {
                    "1": {"scene": "S01", "from": "MICHAEL", "to": "OLIVIA", "confidence": "high"},
                    "2": {
                        "scene": "S01", "from": "MICHAEL", "to": "OLIVIA",
                        "multi_speaker": True, "reply_from": "", "reply_to": "",
                        "confidence": "high",
                    },
                },
            }
            dmap_p.write_text(json.dumps(dmap, ensure_ascii=False), encoding="utf-8")

            r_fail = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "10", "--batch-num", "1",
                "--dialogue-map", str(dmap_p), "--spec", str(spec), "--strict-map",
            )
            self.assertEqual(r_fail.returncode, 1)

            dmap["lines"]["2"]["reply_from"] = "OLIVIA"
            dmap["lines"]["2"]["reply_to"] = "MICHAEL"
            dmap_p.write_text(json.dumps(dmap, ensure_ascii=False), encoding="utf-8")
            r_ok = run_cli(
                SRT_TOOL_PATH, "batch-dump", str(eng),
                "--batch", "10", "--batch-num", "1",
                "--dialogue-map", str(dmap_p), "--spec", str(spec), "--strict-map",
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertIn("đáp=OLIVIA→MICHAEL xưng=tôi gọi=anh", r_ok.stdout)
            self.assertIn("tự xưng=tôi, gọi=cô", r_ok.stdout)
            self.assertIn("tự xưng=anh, gọi=em", r_ok.stdout)
            self.assertIn("block 2..3", r_ok.stdout)

    def test_glossary_ep_markdown_overrides_show_and_word_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            show = d / "show.spec.md"
            ep = d / "E01.spec.md"
            show.write_text(
                "## Thuật ngữ quy ước\n"
                "- `asset` → `nguồn tin`\n\n"
                "```glossary\n"
                + json.dumps({"terms": {"asset": ["cộng sự"]}}, ensure_ascii=False)
                + "\n```\n",
                encoding="utf-8",
            )
            ep.write_text(
                "## Thuật ngữ quy ước\n"
                "- `asset` → `nội gián`\n",
                encoding="utf-8",
            )
            terms, _ = srt_tool.load_glossary_and_typos(show, None, ep)
            self.assertEqual(terms["asset"], ["nội gián"])

            show_only, _ = srt_tool.load_glossary_and_typos(show, None, None)
            self.assertEqual(show_only["asset"], ["cộng sự"])

            # Word boundary: "ER" must not match inside "error"
            orig = [srt_tool.SrtBlock(1, 0, 2000, "Take him to ER.")]
            vi = [srt_tool.SrtBlock(1, 0, 2000, "Có error rồi.")]
            flags = srt_tool.run_submqm_qc(vi, orig, {"ER": ["ER"]}, {})
            self.assertTrue(any(i["type"] == "GLOSSARY_MISS" for f in flags for i in f["issues"]))

    def test_build_bad_shots_and_snap_2frame_respects_shot_cut(self):
        # snap_2frame must NOT stretch block 1 past shot cut 3000ms
        blocks = [
            srt_tool.SrtBlock(1, 1000, 2917, "Một."),
            srt_tool.SrtBlock(2, 3100, 4800, "Hai."),
        ]
        snapped, _, _ = srt_tool.snap_blocks_to_shots(
            blocks, [3000], fps=23.976, snap_shots=True, snap_2frame=True
        )
        self.assertEqual(snapped[0].end_ms, 2917)

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            tr = d / "tr.json"
            out = d / "ep.vi.srt"
            eng.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8", newline="")
            tr.write_text(json.dumps({"1": "Chào."}), encoding="utf-8")
            bad = run_cli(
                SRT_TOOL_PATH, "build", str(eng), str(tr), str(out),
                "--shots", str(d / "missing.json"), "--snap-shots",
            )
            self.assertEqual(bad.returncode, 1)
            self.assertIn("Không tìm thấy file --shots", bad.stderr)

    def test_memory_update_long_terms_and_corrupt_json_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mem = d / "memory.json"
            mem.write_text("{broken json", encoding="utf-8")
            long_terms = ",".join(f"Term{i:03d}" for i in range(45))
            self.assertGreater(len(long_terms), 260)
            res = run_cli(
                SRT_TOOL_PATH, "memory-update", str(mem),
                "--terms-added", long_terms,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("[WARN]", res.stderr)
            data = json.loads(mem.read_text(encoding="utf-8"))
            self.assertEqual(len(data["terms_delta"]), 40)

    def test_detect_silences_closes_trailing_silence(self):
        fake_stderr = "silence_start: 1.0\nsilence_end: 1.4 | silence_duration: 0.4\nsilence_start: 2.2\n"
        with mock.patch.object(
            srt_tool.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "", fake_stderr),
        ):
            hits = srt_tool.detect_silences("ffmpeg", Path("fake.mkv"), 5000, 8000, min_dur=0.1)
        self.assertEqual(hits, [(6000, 6400, 0.4), (7200, 8000, 0.8)])

    def test_extract_frames_clean_zoom_unsorted_cuts_and_bad_shots(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "zoom_0001_0002.jpg").write_bytes(b"old")
            (d / "grid_0001_0002.jpg").write_bytes(b"old")
            extract_frames.clean_stale_outputs(d)
            self.assertFalse((d / "zoom_0001_0002.jpg").exists())
            self.assertFalse((d / "grid_0001_0002.jpg").exists())

            srt = d / "ep.srt"
            srt.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8", newline="")
            mkv = d / "ep.mkv"
            mkv.write_bytes(b"fake")
            bad_shots = d / "bad.json"
            bad_shots.write_text("{bad", encoding="utf-8")
            if HAS_FFMPEG:
                res = run_cli(EXTRACT_FRAMES_PATH, str(mkv), str(srt), "--shots", str(bad_shots))
                self.assertEqual(res.returncode, 1)
                self.assertIn("Lỗi đọc --shots", res.stderr)

        ef_blocks = [
            extract_frames.SubtitleBlock(1, "00:00:01.000", "A.", 1000, 1500),
            extract_frames.SubtitleBlock(2, "00:00:01.600", "B.", 1600, 2100),
        ]
        # Unsorted shot_cuts_ms must still split scenes accurately
        scenes = extract_frames.build_scenes(ef_blocks, scene_gap_ms=2000, shot_cuts_ms=[5000, 1550, 200])
        self.assertEqual(len(scenes), 2)

    def test_sdh_to_eng_cleans_temp_on_empty_clean_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mkv = d / "ep.mkv"
            mkv.write_bytes(b"fake")
            out_eng = d / "ep.eng.srt"
            sdh_tmp = d / "ep.sdh.srt"
            streams = [make_stream(2, title="SDH", hearing_impaired=1)]

            def fake_extract(_ff, _m, _idx, out_srt, _codec=""):
                out_srt.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\n[ALARM]\r\n", encoding="utf-8")

            with (
                mock.patch.object(sdh_to_eng.srt_tool, "probe_subtitle_streams", return_value=streams),
                mock.patch.object(sdh_to_eng, "extract_stream", side_effect=fake_extract),
                redirect_stderr(io.StringIO()),
                redirect_stdout(io.StringIO()),
            ):
                rc = sdh_to_eng.process_mkv("ffmpeg", mkv, out_eng, delete_sdh_now=True, dry_run=False)
            self.assertEqual(rc, 1)
            self.assertFalse(sdh_tmp.exists(), "Phải xóa .sdh.srt tạm kể cả khi lọc ra rỗng")

    def test_mux_preserves_eng_srt_on_failure_and_recursive_skips_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sub_dir = d / "S01"
            sub_dir.mkdir()
            out_dir = d / "mux"
            (out_dir / "S01").mkdir(parents=True)

            mkv = sub_dir / "ep01.mkv"
            mkv.write_bytes(b"fake")
            eng = sub_dir / "ep01.eng.srt"
            eng.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nHi.\r\n", encoding="utf-8")
            vi = sub_dir / "ep01.vi.srt"
            vi.write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nChào.\r\n", encoding="utf-8")
            # Pre-existing muxed output must be ignored by --recursive when out_dir != src_dir
            (out_dir / "S01" / "ep01.mkv").write_bytes(b"fake")
            (out_dir / "S01" / "ep01.vi.srt").write_text("1\r\n00:00:01,000 --> 00:00:02,000\r\nChào.\r\n", encoding="utf-8")

            targets = mux_cleanup.find_targets(d, "*.mkv", recursive=True, out_dir=out_dir)
            self.assertEqual([t[0].resolve() for t in targets], [mkv.resolve()])
            # When out_dir == src_dir, files must NOT be silently hidden
            targets_same = mux_cleanup.find_targets(sub_dir, "*.mkv", recursive=False, out_dir=sub_dir)
            self.assertEqual([t[0].resolve() for t in targets_same], [mkv.resolve()])

            fake_info = {"tracks": [{"id": 2, "type": "subtitles", "properties": {"language": "eng"}}]}
            with (
                mock.patch.object(mux_cleanup, "find_mkvmerge", return_value="mkvmerge"),
                mock.patch.object(mux_cleanup, "identify_mkv", return_value=fake_info),
                mock.patch.object(
                    mux_cleanup.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 2, "", "boom"),
                ),
                mock.patch.object(
                    sys, "argv",
                    [str(MUX_CLEANUP_PATH), "--src-dir", str(d), "--out-dir", str(out_dir), "--recursive"],
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                rc = mux_cleanup.main()
            self.assertEqual(rc, 1)
            self.assertTrue(eng.is_file(), "Không được xóa .eng.srt khi mkvmerge thất bại")

    def test_build_rejects_null_or_empty_dialogue_unless_allow_empty(self):
        eng_srt = (
            "1\r\n00:00:01,000 --> 00:00:02,000\r\n<i>♪ Intro ♪</i>\r\n\r\n"
            "2\r\n00:00:03,000 --> 00:00:04,500\r\nWait, don't shoot!\r\n\r\n"
            "3\r\n00:00:05,000 --> 00:00:07,000\r\n- Where is he?\r\n- Upstairs.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            tr = d / "tr.json"
            out = d / "ep.vi.srt"
            eng.write_text(eng_srt, encoding="utf-8", newline="")
            tr.write_text(json.dumps({"1": None, "2": "", "3": "Hắn ở đâu rồi?"}, ensure_ascii=False), encoding="utf-8")

            r_fail = run_cli(SRT_TOOL_PATH, "build", str(eng), str(tr), str(out))
            self.assertEqual(r_fail.returncode, 1)
            self.assertIn("#0002", r_fail.stderr)
            self.assertIn("Wait, don't shoot!", r_fail.stderr)
            self.assertFalse(out.exists())

            r_ok = run_cli(SRT_TOOL_PATH, "build", str(eng), str(tr), str(out), "--allow-empty")
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertIn("phủ thoại EN: 1/2", r_ok.stdout)
            self.assertIn("gốc có thoại 2 người nhưng bản dịch chỉ có 1 dòng", r_ok.stderr)

    def test_find_translation_gaps_qc_and_audit_strict_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            eng = d / "ep.eng.srt"
            vi = d / "ep.vi.srt"
            eng.write_text(
                "1\r\n00:00:01,000 --> 00:00:03,000\r\n- Where is the key?\r\n- Under the mat.\r\n\r\n"
                "2\r\n00:00:04,000 --> 00:00:07,000\r\nI'll have to check her chart. They were updating her blood work.\r\n\r\n"
                "3\r\n00:00:08,000 --> 00:00:10,000\r\nGo now.\r\n\r\n"
                "4\r\n00:00:11,000 --> 00:00:12,500\r\nBashir Hamed.\r\n\r\n"
                "5\r\n00:00:13,000 --> 00:00:14,500\r\nCan you grab that\r\n\r\n"
                "6\r\n00:00:14,600 --> 00:00:17,000\r\nbriefcase for me before the meeting starts?\r\n",
                encoding="utf-8",
                newline="",
            )
            # 1: sót lượt người nói thứ 2; 2: dịch hụt (<42%); 3: chép nguyên tiếng Anh; 4: tên riêng (bỏ qua);
            # 5+6: rebalance kéo dài sang 5 khiến 6 ngắn nhưng tổng 5+6 bình thường (KHÔNG được báo nhầm!)
            vi.write_text(
                "1\r\n00:00:01,000 --> 00:00:03,000\r\nChìa khóa ở đâu?\r\n\r\n"
                "2\r\n00:00:04,000 --> 00:00:07,000\r\nTôi sẽ xem bệnh án.\r\n\r\n"
                "3\r\n00:00:08,000 --> 00:00:10,000\r\nGo now.\r\n\r\n"
                "4\r\n00:00:11,000 --> 00:00:12,500\r\nBashir Hamed.\r\n\r\n"
                "5\r\n00:00:13,000 --> 00:00:14,500\r\nAnh lấy giúp tôi cái cặp hồ sơ kia\r\n\r\n"
                "6\r\n00:00:14,600 --> 00:00:17,000\r\ntrước giờ họp nhé?\r\n",
                encoding="utf-8",
                newline="",
            )
            r_qc = run_cli(SRT_TOOL_PATH, "qc", str(vi), "--orig", str(eng), "--json")
            self.assertEqual(r_qc.returncode, 0, r_qc.stderr)
            counts = json.loads(r_qc.stdout)["counts"]
            self.assertEqual(counts.get("MISSING_SPEAKER_LINE"), 1)
            self.assertEqual(counts.get("UNDER_TRANSLATED"), 1)
            self.assertEqual(counts.get("UNTRANSLATED_COPY"), 1)

            r_aud = run_cli(SRT_TOOL_PATH, "audit", str(vi), "--orig", str(eng), "--strict-sync")
            self.assertEqual(r_aud.returncode, 1, r_aud.stdout)
            self.assertIn("bỏ sót lượt người nói thứ 2", r_aud.stdout)
            self.assertIn("Nghi dịch hụt", r_aud.stdout)
            self.assertIn("Nghi chép nguyên câu tiếng Anh", r_aud.stdout)
            self.assertNotIn("#6:", r_aud.stdout)
            self.assertNotIn("Bashir Hamed", r_aud.stdout)

    def test_audit_strict_pronouns_fails_missing_reply_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            spec = d / "show.spec.md"
            spec.write_text(
                "```pronoun-matrix\n" + json.dumps({
                    "characters": {
                        "A": {"name": "A", "gender": "M", "age": 30},
                        "B": {"name": "B", "gender": "F", "age": 30},
                    },
                    "rules": [
                        {"from": "A", "to": "B", "mode": "default", "self": ["tôi"], "addr": ["cô"]},
                        {"from": "B", "to": "A", "mode": "default", "self": ["tôi"], "addr": ["anh"]},
                    ],
                }) + "\n```\n",
                encoding="utf-8",
            )
            orig = d / "ep.eng.srt"
            vi = d / "ep.vi.srt"
            dmap = d / "dialogue_map.json"
            orig.write_text("1\r\n00:00:01,000 --> 00:00:03,000\r\n- Hey.\r\n- Bye.\r\n", encoding="utf-8", newline="")
            vi.write_text("1\r\n00:00:01,000 --> 00:00:03,000\r\nChào cô.\r\n", encoding="utf-8", newline="")
            dmap.write_text(json.dumps({
                "scenes": [{"id": "S01", "mode": "default", "present": ["A", "B"]}],
                "lines": {"1": {"scene": "S01", "from": "A", "to": "B", "reply_from": "B", "reply_to": "A", "confidence": "high"}},
            }), encoding="utf-8")
            res = run_cli(
                SRT_TOOL_PATH, "audit", str(vi), "--orig", str(orig),
                "--pronouns", str(dmap), "--spec", str(spec), "--strict-pronouns",
            )
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("2 lượt nói nhưng phụ đề chỉ có 1 dòng", res.stdout)


if __name__ == "__main__":
    unittest.main()
