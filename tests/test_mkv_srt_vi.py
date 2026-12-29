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

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


srt_tool = load_module("srt_tool_under_test", SRT_TOOL_PATH)
extract_frames = load_module("extract_frames_under_test", EXTRACT_FRAMES_PATH)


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


if __name__ == "__main__":
    unittest.main()
