#!/usr/bin/env python3
"""Trích xuất ảnh JPEG ngữ cảnh từ file .mkv theo mốc thời gian phụ đề .srt.

Hỗ trợ chạy song song (--workers), tự bỏ qua block nhạc/credit không cần thiết,
lọc theo khoảng block (--start-block / --end-block), chỉ định thư mục đầu ra
(--out-dir), và ghép ảnh lưới contact sheet (--grid COLSxROWS) có gắn nhãn
số block + timestamp để giảm mạnh số lượt đọc ảnh và token.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

TIMESTAMP_RE = re.compile(
    r"^(\d+:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d+:\d{2}:\d{2}[,.]\d{3})"
)
CREDIT_RE = re.compile(
    r"captioning sponsored by|captioned by|media access group|wgbh\.org|access\.wgbh\.org|subtitles by",
    re.I,
)
GRID_RE = re.compile(r"^(\d+)x(\d+)$", re.I)
PRONOUN_RISK_TITLE_RE = re.compile(
    r"\b(?:mr|mrs|ms|dr|prof|sir|ma['’]am|boss|dad|mom|mommy|mother|father|son|daughter|honey|babe|partner|chief|captain|detective|judge|your\s+honor|officer|sarge|agent|director|senator|general)\b\.?",
    re.I,
)
VOCATIVE_STOPWORDS = frozenset({
    "well", "yeah", "yes", "no", "nope", "nah", "hey", "hi", "hello", "bye",
    "oh", "ah", "uh", "um", "wait", "look", "listen", "please", "sorry", "okay",
    "ok", "sure", "right", "actually", "maybe", "honestly", "seriously", "really",
    "because", "when", "if", "but", "and", "so", "now", "then", "here", "there",
    "today", "tonight", "tomorrow", "yesterday", "thanks", "thank", "god", "jesus",
    "christ", "hell", "damn", "fine", "good", "great", "true", "wrong", "come",
    "stop", "help", "hold", "stay", "tell", "give", "take", "make", "just",
    "still", "sir", "boss", "doctor", "agent", "dad", "mom", "honey", "babe",
    "man", "dude", "guy", "guys", "folks", "people", "everyone", "everybody",
    "someone", "anybody", "nobody", "what", "who", "where", "why", "how",
})
VOCATIVE_LEAD_RE = re.compile(r"(?:^|[.?!]\s+|-\s+)([A-Z][a-z]{2,15}),\s")
VOCATIVE_TAIL_RE = re.compile(r",\s+([A-Z][a-z]{2,15})[.?!](?:\s|$)")

FONT_CANDIDATES = (
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


@dataclass
class SubtitleBlock:
    index: int
    start_time: str  # Định dạng HH:MM:SS.mmm dùng cho ffmpeg -ss
    text: str
    start_ms: int = 0
    end_ms: int = 0


def parse_ms(ts: str) -> int:
    h, m, s, ms = map(int, re.split(r"[:.,]", ts.strip()))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def configure_utf8_console() -> None:
    """Đảm bảo in đường dẫn có dấu tiếng Việt không lỗi encoding trên Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def check_ffmpeg() -> str:
    """Kiểm tra ffmpeg đã có trên PATH chưa; nếu chưa thì báo rõ lệnh cài."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        return ffmpeg_bin

    print(
        "Lỗi: Chưa tìm thấy `ffmpeg` trên hệ thống (không có trong PATH).\n"
        "Vui lòng cài đặt `ffmpeg` trước khi chạy script:\n"
        "  - Windows (winget): winget install Gyan.FFmpeg\n"
        "  - Windows (Chocolatey): choco install ffmpeg\n"
        "  - Windows (Scoop): scoop install ffmpeg\n"
        "  - macOS (Homebrew): brew install ffmpeg\n"
        "  - Ubuntu/Debian: sudo apt update && sudo apt install -y ffmpeg\n"
        "Sau khi cài trên Windows, hãy mở lại terminal để cập nhật PATH.",
        file=sys.stderr,
    )
    sys.exit(1)


def find_font_file() -> str | None:
    """Tìm font TTF/TTC sẵn có trên hệ thống để vẽ nhãn lên ảnh lưới."""
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def escape_filter_value(value: str) -> str:
    """Escape ký tự đặc biệt cho cú pháp filtergraph của ffmpeg."""
    return (
        value.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
    )


def read_srt_text(srt_path: Path) -> str:
    """Đọc file .srt hỗ trợ UTF-8 (có/không BOM) và fallback cp1252 nếu cần."""
    try:
        return srt_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        print(
            f"Cảnh báo: Không đọc được `{srt_path}` bằng UTF-8, thử chuyển sang cp1252.",
            file=sys.stderr,
        )
        return srt_path.read_text(encoding="cp1252")


def parse_srt(srt_path: Path) -> list[SubtitleBlock]:
    """Parse các block phụ đề từ file .srt (số thứ tự, mốc bắt đầu, nội dung)."""
    raw = read_srt_text(srt_path)
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    blocks: list[SubtitleBlock] = []
    for chunk_num, chunk in enumerate(re.split(r"\n[ \t]*\n+", normalized), start=1):
        lines = chunk.split("\n")
        if len(lines) < 2:
            print(
                f"Cảnh báo: Bỏ qua block thứ {chunk_num} vì thiếu dòng timestamp.",
                file=sys.stderr,
            )
            continue

        index_line = lines[0].strip()
        try:
            block_index = int(index_line)
        except ValueError:
            print(
                f"Cảnh báo: Bỏ qua block thứ {chunk_num} vì số thứ tự không hợp lệ: {index_line!r}",
                file=sys.stderr,
            )
            continue

        ts_match = TIMESTAMP_RE.match(lines[1].strip())
        if not ts_match:
            print(
                f"Cảnh báo: Bỏ qua block {block_index} vì timestamp không hợp lệ: {lines[1]!r}",
                file=sys.stderr,
            )
            continue

        start_time = ts_match.group(1).replace(",", ".")
        start_ms = parse_ms(ts_match.group(1))
        end_ms = parse_ms(ts_match.group(2))
        text = "\n".join(lines[2:]).strip()
        blocks.append(
            SubtitleBlock(
                index=block_index,
                start_time=start_time,
                text=text,
                start_ms=start_ms,
                end_ms=end_ms,
            )
        )

    return blocks


def fmt_ffmpeg_ts(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def compute_sample_time(block: SubtitleBlock, sample_ratio: float = 0.35) -> str:
    """Tính mốc lấy frame trong block để tránh trúng frame chuyển cảnh ở sát start_time."""
    if sample_ratio <= 0.0 or block.end_ms <= block.start_ms:
        return block.start_time
    dur = block.end_ms - block.start_ms
    if dur < 300:
        return block.start_time
    offset = min(max(120, int(round(dur * sample_ratio))), 1500)
    offset = min(offset, dur - 80)
    if offset <= 0:
        return block.start_time
    return fmt_ffmpeg_ts(block.start_ms + offset)


def is_multi_speaker_block(text: str) -> bool:
    plain = re.sub(r"</?i>", "", text).strip()
    lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    if len(lines) >= 2 and sum(1 for ln in lines if ln.startswith("-")) >= 2:
        return True
    return bool(re.match(r"^(?:both|all)\s*:", plain, re.I))


def has_vocative_cue(plain: str) -> bool:
    for pat in (VOCATIVE_LEAD_RE, VOCATIVE_TAIL_RE):
        for m in pat.finditer(plain):
            if m.group(1).lower() not in VOCATIVE_STOPWORDS:
                return True
    return False


def detect_block_pronoun_risks(text: str, prev_gap_ms: int | None = None) -> list[str]:
    risks: list[str] = []
    plain = re.sub(r"</?i>", "", text).strip()
    if is_multi_speaker_block(text):
        risks.append("multi_speaker")
    if PRONOUN_RISK_TITLE_RE.search(plain):
        risks.append("title_cue")
    if has_vocative_cue(plain):
        risks.append("vocative_cue")
    if "<i>" in text and (prev_gap_ms is None or prev_gap_ms >= 1200):
        risks.append("italic_offscreen")
    return risks


def _has_cut_between(prev_end_ms: int, cur_start_ms: int, shot_cuts_ms: list[int] | None) -> bool:
    if not shot_cuts_ms:
        return False
    return any(prev_end_ms - 150 <= c <= cur_start_ms + 200 for c in shot_cuts_ms)


def select_smart_blocks(
    blocks: list[SubtitleBlock],
    gap_threshold_ms: int = 1500,
    dense_step: int = 5,
    focus_pronouns: bool = False,
    shot_cuts_ms: list[int] | None = None,
) -> list[SubtitleBlock]:
    """Chọn mốc chụp thông minh theo khoảng lặng chuyển cảnh, cú cắt máy và điểm rủi ro xưng hô.

    - Luôn chụp block đầu tiên.
    - Bắt buộc chụp ngay khi khoảng nghỉ >= gap_threshold_ms hoặc có cú cắt cảnh thật (--shots).
    - Khi bật focus_pronouns, bắt buộc chụp thêm turn thứ 2 của mỗi cảnh mới (shot đối diện
      người nghe B) và các block đa nhân vật / danh xưng / gọi tên / thoại ngoài hình.
    - Trong cùng cảnh thoại dồn dập, giãn thưa theo dense_step để tránh ô trùng lặp.
    """
    if not blocks:
        return []
    selected = [blocks[0]]
    since_last = 0
    scene_turn = 1
    for prev, cur in zip(blocks, blocks[1:]):
        gap_ms = cur.start_ms - prev.end_ms
        since_last += 1
        new_scene = gap_ms >= gap_threshold_ms or (
            bool(shot_cuts_ms) and _has_cut_between(prev.end_ms, cur.start_ms, shot_cuts_ms)
        )
        if new_scene:
            scene_turn = 1
        else:
            scene_turn += 1
        force = new_scene or since_last >= dense_step
        if not force and focus_pronouns:
            # Turn thứ 2 trong cảnh mới thường là reverse-shot lộ mặt người nghe B
            if scene_turn == 2 or detect_block_pronoun_risks(cur.text, gap_ms):
                force = True
        if force:
            selected.append(cur)
            since_last = 0
    return selected


def build_scenes(
    blocks: list[SubtitleBlock],
    scene_gap_ms: int = 2000,
    shot_cuts_ms: list[int] | None = None,
) -> list[dict]:
    """Gom nhóm block thoại thành danh sách cảnh theo khoảng nghỉ >= scene_gap_ms (hoặc cú cắt máy --shots)."""
    if not blocks:
        return []
    groups: list[list[tuple[SubtitleBlock, int | None]]] = [[(blocks[0], None)]]
    for prev, cur in zip(blocks, blocks[1:]):
        gap_ms = cur.start_ms - prev.end_ms
        if gap_ms >= scene_gap_ms or _has_cut_between(prev.end_ms, cur.start_ms, shot_cuts_ms):
            groups.append([(cur, gap_ms)])
        else:
            groups[-1].append((cur, gap_ms))

    scenes: list[dict] = []
    for idx, grp in enumerate(groups, start=1):
        risk_blocks = [
            b.index for b, g in grp if detect_block_pronoun_risks(b.text, g)
        ]
        scenes.append({
            "id": f"S{idx:02d}",
            "start_block": grp[0][0].index,
            "end_block": grp[-1][0].index,
            "start_time": grp[0][0].start_time,
            "end_time": fmt_ffmpeg_ts(grp[-1][0].end_ms),
            "count": len(grp),
            "risk_blocks": risk_blocks,
        })
    return scenes


def is_non_dialogue(text: str) -> bool:
    """Nhận diện block nhạc thuần (♪) hoặc credit phụ đề không cần chụp ảnh."""
    plain = re.sub(r"</?i>", "", text).strip()
    if not plain:
        return True
    if CREDIT_RE.search(plain):
        return True
    non_empty = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    return bool(non_empty) and all("♪" in ln for ln in non_empty)


def clean_stale_outputs(output_dir: Path) -> None:
    """Xóa ảnh frame_*.jpg và grid_*.jpg cũ trong thư mục đầu ra."""
    for pattern in ("frame_*.jpg", "grid_*.jpg"):
        for old_file in output_dir.glob(pattern):
            if old_file.is_file():
                old_file.unlink()


def build_video_filter(
    width: int,
    label: str | None,
    font_file: str | None,
) -> str:
    vf = f"scale={width}:-2,setsar=1"
    if label and font_file:
        font_size = max(12, min(20, width // 22))
        esc_font = escape_filter_value(font_file)
        esc_label = escape_filter_value(label)
        vf += (
            f",drawtext=fontfile='{esc_font}':text='{esc_label}'"
            f":x=6:y=6:fontsize={font_size}:fontcolor=white"
            f":box=1:boxcolor=black@0.65:boxborderw=3"
        )
    return vf


def extract_frame(
    ffmpeg_bin: str,
    mkv_path: Path,
    block: SubtitleBlock,
    output_path: Path,
    width: int,
    quality: int,
    label: str | None,
    font_file: str | None,
    keyframes_only: bool = False,
    seek_time: str | None = None,
) -> tuple[bool, str]:
    """Chụp 1 frame JPEG nhẹ tại mốc seek_time (hoặc block.start_time) bằng ffmpeg."""
    ts = seek_time or block.start_time
    def run_once(use_nokey: bool) -> subprocess.CompletedProcess[str]:
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            "1",
            "-ss",
            ts,
        ]
        if use_nokey:
            cmd.extend(["-skip_frame", "nokey"])
        cmd.extend([
            "-i",
            str(mkv_path),
            "-frames:v",
            "1",
            "-vf",
            build_video_filter(width, label, font_file),
            "-q:v",
            str(quality),
            str(output_path),
        ])
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    result = run_once(keyframes_only)
    if (
        keyframes_only
        and (result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0)
    ):
        # Fallback khi mốc thời gian rơi sau keyframe cuối cùng trong GOP/video
        result = run_once(False)
    if result.returncode != 0:
        return False, result.stderr.strip() or f"ffmpeg thoát với mã {result.returncode}"
    if not output_path.is_file() or output_path.stat().st_size == 0:
        return False, "không tạo được file ảnh (có thể mốc thời gian vượt quá độ dài video)"
    return True, ""


def build_grid_sheet(
    ffmpeg_bin: str,
    tile_paths: list[Path],
    cols: int,
    rows: int,
    output_path: Path,
    quality: int = 4,
) -> tuple[bool, str]:
    """Ghép danh sách tile JPEG thành 1 ảnh lưới contact sheet duy nhất bằng ffmpeg."""
    cmd = [ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for tile in tile_paths:
        cmd.extend(["-i", str(tile)])

    inputs = "".join(f"[{i}:v]" for i in range(len(tile_paths)))
    filter_complex = (
        f"{inputs}concat=n={len(tile_paths)}:v=1:a=0,"
        f"tile={cols}x{rows}:padding=4:margin=4:color=black"
    )
    cmd.extend([
        "-filter_complex",
        filter_complex,
        "-frames:v",
        "1",
        "-q:v",
        str(quality),
        str(output_path),
    ])
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        return False, result.stderr.strip() or f"ffmpeg thoát với mã {result.returncode}"
    if not output_path.is_file() or output_path.stat().st_size == 0:
        return False, "không tạo được ảnh lưới"
    return True, ""


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Giá trị phải là số nguyên dương.") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("Giá trị phải >= 1.")
    return parsed


def parse_grid(value: str) -> tuple[int, int]:
    m = GRID_RE.match(value.strip())
    if not m:
        raise argparse.ArgumentTypeError("Định dạng --grid phải là COLSxROWS, ví dụ 4x4 hoặc 3x3.")
    cols, rows = int(m.group(1)), int(m.group(2))
    if cols < 1 or rows < 1 or cols * rows > 36:
        raise argparse.ArgumentTypeError("--grid phải có cols >= 1, rows >= 1 và tối đa 36 ô.")
    return cols, rows


def build_parser() -> argparse.ArgumentParser:
    default_workers = max(1, min(4, os.cpu_count() or 2))
    parser = argparse.ArgumentParser(
        description=(
            "Trích xuất ảnh ngữ cảnh JPEG từ file video .mkv dựa trên mốc thời gian "
            "của từng block trong file phụ đề .srt."
        )
    )
    parser.add_argument("mkv_path", help="Đường dẫn tới file video .mkv")
    parser.add_argument("srt_path", help="Đường dẫn tới file phụ đề .srt tiếng Anh")
    parser.add_argument(
        "step",
        nargs="?",
        default=3,
        type=positive_int,
        help="Bước nhảy block thoại khi chụp ảnh (mặc định: 3)",
    )
    parser.add_argument(
        "--out-dir",
        help="Thư mục lưu ảnh đầu ra (mặc định: ./temp_frames)",
    )
    parser.add_argument(
        "--workers",
        type=positive_int,
        default=default_workers,
        help=f"Số tiến trình ffmpeg chạy song song (mặc định: {default_workers})",
    )
    parser.add_argument(
        "--width",
        type=positive_int,
        default=None,
        help="Chiều rộng mỗi ảnh/ô tính bằng px (mặc định: 640, hoặc 320 khi dùng --grid)",
    )
    parser.add_argument(
        "--quality",
        type=int,
        choices=range(2, 32),
        metavar="2-31",
        default=5,
        help="Chất lượng JPEG (-q:v, nhỏ hơn là nét hơn; mặc định: 5)",
    )
    parser.add_argument(
        "--grid",
        type=parse_grid,
        default=None,
        metavar="COLSxROWS",
        help="Ghép ảnh thành lưới contact sheet (VD: 4x4) có nhãn #block & timestamp để tiết kiệm token",
    )
    parser.add_argument(
        "--no-label",
        action="store_true",
        help="Không vẽ nhãn #block và timestamp lên ô ảnh khi dùng --grid",
    )
    parser.add_argument(
        "--keep-frames",
        action="store_true",
        help="Giữ lại các file frame_XXXX.jpg lẻ sau khi đã ghép lưới --grid",
    )
    parser.add_argument(
        "--start-block",
        type=positive_int,
        default=None,
        help="Chỉ trích xuất từ số block này trở đi",
    )
    parser.add_argument(
        "--end-block",
        type=positive_int,
        default=None,
        help="Chỉ trích xuất đến số block này",
    )
    parser.add_argument(
        "--keep-non-dialogue",
        action="store_true",
        help="Không tự động bỏ qua block nhạc thuần (♪) và credit phụ đề",
    )
    parser.add_argument(
        "--smart",
        action="store_true",
        help="Chọn mốc thông minh: bắt buộc chụp sau khoảng lặng dài và nới thưa khi thoại dày",
    )
    parser.add_argument(
        "--gap-threshold",
        type=positive_int,
        default=1500,
        metavar="MS",
        help="Ngưỡng khoảng nghỉ (ms) để bắt buộc chụp trong chế độ --smart (mặc định: 1500)",
    )
    parser.add_argument(
        "--dense-step",
        type=positive_int,
        default=5,
        metavar="N",
        help="Bước nhảy trong cùng cảnh thoại dồn dập khi bật --smart (mặc định: 5)",
    )
    parser.add_argument(
        "--keyframes-only",
        action="store_true",
        help="Thêm -skip_frame nokey khi giải mã MKV nặng để seek nhanh hơn (có thể lệch ±1-2s)",
    )
    parser.add_argument(
        "--sample-ratio",
        type=float,
        default=0.35,
        metavar="0-0.9",
        help="Vị trí lấy mẫu trong thời lượng block (mặc định: 0.35; 0 = đúng start_time)",
    )
    parser.add_argument(
        "--focus-pronouns",
        action="store_true",
        help="Trong --smart, bắt buộc chụp thêm block 2 người, danh xưng, thoại ngoài hình <i>",
    )
    parser.add_argument(
        "--scene-gap",
        type=positive_int,
        default=2000,
        metavar="MS",
        help="Ngưỡng khoảng nghỉ (ms) để gom scenes trong frames_map.json (mặc định: 2000)",
    )
    parser.add_argument(
        "--verify-scenes",
        action="store_true",
        help="Chụp phóng cận exact-seek (tắt keyframes-only, 480px) cho các block rủi ro xưng hô",
    )
    parser.add_argument(
        "--scene-ids",
        default=None,
        help="Chỉ định danh sách cảnh cho --verify-scenes (VD: S04,S11)",
    )
    parser.add_argument(
        "--shots",
        default=None,
        help="File shot_cuts.json từ `srt_tool.py shot-cuts` để tách cảnh & chụp sau cú cắt thật",
    )
    return parser


def write_frames_manifest(
    output_dir: Path,
    is_partial: bool,
    mode: str,
    grid: tuple[int, int] | None,
    smart: bool,
    keyframes_only: bool,
    new_entries: list[dict],
    scenes: list[dict] | None = None,
) -> Path:
    """Ghi (hoặc hợp nhất khi zoom partial) manifest frames_map.json ánh xạ ảnh -> block."""
    manifest_path = output_dir / "frames_map.json"
    key = "sheets" if mode == "grid" else "frames"
    data: dict = {
        "mode": mode,
        "grid": f"{grid[0]}x{grid[1]}" if grid else None,
        "smart": smart,
        "keyframes_only": keyframes_only,
        "scenes": scenes or [],
        "sheets": [],
        "frames": [],
    }
    if is_partial and manifest_path.is_file():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                data["sheets"] = list(existing.get("sheets") or [])
                data["frames"] = list(existing.get("frames") or [])
                if existing.get("scenes") and not scenes:
                    data["scenes"] = list(existing["scenes"])
                if existing.get("grid"):
                    data["grid"] = existing["grid"]
        except json.JSONDecodeError:
            pass

    existing_by_file = {item.get("file"): i for i, item in enumerate(data[key]) if isinstance(item, dict)}
    for entry in new_entries:
        fname = entry["file"]
        if fname in existing_by_file:
            data[key][existing_by_file[fname]] = entry
        else:
            existing_by_file[fname] = len(data[key])
            data[key].append(entry)

    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def main() -> int:
    configure_utf8_console()
    args = build_parser().parse_args()
    t0 = time.perf_counter()

    ffmpeg_bin = check_ffmpeg()

    mkv_path = Path(args.mkv_path).expanduser().resolve()
    srt_path = Path(args.srt_path).expanduser().resolve()
    step: int = args.step

    if not mkv_path.is_file():
        print(f"Lỗi: Không tìm thấy file video: {mkv_path}", file=sys.stderr)
        return 1
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file phụ đề: {srt_path}", file=sys.stderr)
        return 1
    if args.start_block and args.end_block and args.end_block < args.start_block:
        print("Lỗi: --end-block phải >= --start-block.", file=sys.stderr)
        return 1
    if not (0.0 <= args.sample_ratio <= 0.9):
        print("Lỗi: --sample-ratio phải nằm trong [0.0, 0.9].", file=sys.stderr)
        return 1

    all_blocks = parse_srt(srt_path)
    if not all_blocks:
        print(f"Lỗi: Không parse được block phụ đề nào từ: {srt_path}", file=sys.stderr)
        return 1

    filtered = all_blocks
    if args.start_block is not None:
        filtered = [b for b in filtered if b.index >= args.start_block]
    if args.end_block is not None:
        filtered = [b for b in filtered if b.index <= args.end_block]

    skipped_non_dialogue = 0
    if not args.keep_non_dialogue:
        before = len(filtered)
        filtered = [b for b in filtered if not is_non_dialogue(b.text)]
        skipped_non_dialogue = before - len(filtered)

    shot_cuts_ms: list[int] | None = None
    if args.shots:
        sp = Path(args.shots).expanduser().resolve()
        if not sp.is_file():
            print(f"Lỗi: Không tìm thấy file --shots: {sp}", file=sys.stderr)
            return 1
        shot_cuts_ms = [int(c) for c in (json.loads(sp.read_text(encoding="utf-8-sig")).get("cuts_ms") or [])]

    scenes = build_scenes(filtered, scene_gap_ms=args.scene_gap, shot_cuts_ms=shot_cuts_ms)
    effective_keyframes = False if args.verify_scenes else args.keyframes_only
    effective_ratio = 0.40 if (args.verify_scenes and args.sample_ratio == 0.35) else args.sample_ratio

    if args.verify_scenes:
        wanted_ids = {
            s.strip().upper() for s in (args.scene_ids or "").split(",") if s.strip()
        }
        risk_set: set[int] = set()
        for sc in scenes:
            if wanted_ids and sc["id"] not in wanted_ids:
                continue
            sc_blocks = [b.index for b in filtered if sc["start_block"] <= b.index <= sc["end_block"]]
            if sc["risk_blocks"]:
                risk_set.update(sc["risk_blocks"])
                # Luôn chụp thêm tối đa 2 câu mở cảnh (người nói A + reverse-shot người nghe B)
                risk_set.update(sc_blocks[:2])
            elif wanted_ids:
                risk_set.update(sc_blocks)
        selected = [b for b in filtered if b.index in risk_set]
    elif args.smart:
        selected = select_smart_blocks(
            filtered,
            gap_threshold_ms=args.gap_threshold,
            dense_step=args.dense_step,
            focus_pronouns=args.focus_pronouns,
            shot_cuts_ms=shot_cuts_ms,
        )
    else:
        selected = filtered[::step]
    if not selected:
        print("Lỗi: Không còn block nào sau khi lọc để trích xuất.", file=sys.stderr)
        return 1

    output_dir = (
        Path(args.out_dir).expanduser().resolve()
        if args.out_dir
        else (Path.cwd() / "temp_frames").resolve()
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    is_partial = (args.start_block is not None) or (args.end_block is not None) or args.verify_scenes
    if is_partial:
        print("Chế độ trích xuất cục bộ / verify-scenes: giữ nguyên ảnh cũ trong thư mục đầu ra.")
    else:
        clean_stale_outputs(output_dir)

    grid: tuple[int, int] | None = args.grid if args.grid is not None else ((3, 3) if args.verify_scenes else None)
    width = args.width if args.width is not None else (480 if args.verify_scenes else (320 if grid else 640))
    font_file = find_font_file() if (grid and not args.no_label) else None
    if grid and not args.no_label and not font_file:
        print("Cảnh báo: Không tìm thấy font hệ thống, ảnh lưới sẽ không có nhãn text.", file=sys.stderr)

    print(f"Video: {mkv_path}")
    print(f"SRT: {srt_path}")
    extra = f" | bỏ qua nhạc/credit={skipped_non_dialogue}" if skipped_non_dialogue else ""
    mode_info = f" | grid={grid[0]}x{grid[1]}" if grid else ""
    if args.verify_scenes:
        sel_info = f"verify-scenes(exact, ratio={effective_ratio:.2f})"
    elif args.smart:
        fp = ", focus-pronouns" if args.focus_pronouns else ""
        sel_info = f"smart(gap>={args.gap_threshold}ms, dense={args.dense_step}{fp}, ratio={effective_ratio:.2f})"
    else:
        sel_info = f"step={step}(ratio={effective_ratio:.2f})"
    kf_info = " | keyframes-only" if effective_keyframes else ""
    print(
        f"Tổng số block: {len(all_blocks)}{extra} | scenes={len(scenes)} | {sel_info}{kf_info} | "
        f"width={width}px | workers={args.workers}{mode_info} | Cần trích xuất: {len(selected)}"
    )
    print(f"Thư mục đầu ra: {output_dir}")

    results_by_pos: dict[int, tuple[SubtitleBlock, Path, bool, str, str]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        future_map = {}
        for pos, block in enumerate(selected):
            frame_name = f"frame_{block.index:04d}.jpg"
            frame_path = output_dir / frame_name
            seek_ts = compute_sample_time(block, effective_ratio)
            label = f"#{block.index:04d} {seek_ts[:8]}" if (grid and not args.no_label) else None
            fut = pool.submit(
                extract_frame,
                ffmpeg_bin,
                mkv_path,
                block,
                frame_path,
                width,
                args.quality,
                label,
                font_file,
                effective_keyframes,
                seek_ts,
            )
            future_map[fut] = (pos, block, frame_path, seek_ts)

        for fut in as_completed(future_map):
            pos, block, frame_path, seek_ts = future_map[fut]
            ok, err = fut.result()
            results_by_pos[pos] = (block, frame_path, ok, err, seek_ts)

    succeeded_items: list[tuple[SubtitleBlock, Path, str]] = []
    failed = 0
    for pos in range(len(selected)):
        block, frame_path, ok, err, seek_ts = results_by_pos[pos]
        if ok:
            succeeded_items.append((block, frame_path, seek_ts))
            if not grid:
                preview = " | ".join(line.strip() for line in block.text.splitlines() if line.strip())
                if len(preview) > 60:
                    preview = preview[:57] + "..."
                print(
                    f"[{pos + 1}/{len(selected)}] Block {block.index:04d} "
                    f"@ {seek_ts} -> {frame_path.name} :: {preview}"
                )
        else:
            failed += 1
            print(
                f"[{pos + 1}/{len(selected)}] Lỗi ở block {block.index:04d} @ {seek_ts}: {err}",
                file=sys.stderr,
            )

    if not succeeded_items:
        print(f"Hoàn tất: 0 ảnh thành công, {failed} ảnh lỗi.", file=sys.stderr)
        return 1

    elapsed = time.perf_counter() - t0
    manifest_scenes = None if (args.start_block or args.end_block or args.verify_scenes) else scenes

    if grid:
        cols, rows = grid
        per_sheet = cols * rows
        sheets_ok = 0
        sheets_fail = 0
        created_sheets: list[Path] = []
        sheet_entries: list[dict] = []
        prefix = "zoom" if args.verify_scenes else "grid"
        for start in range(0, len(succeeded_items), per_sheet):
            group = succeeded_items[start : start + per_sheet]
            first_idx = group[0][0].index
            last_idx = group[-1][0].index
            sheet_name = f"{prefix}_{first_idx:04d}_{last_idx:04d}.jpg"
            sheet_path = output_dir / sheet_name
            ok, err = build_grid_sheet(
                ffmpeg_bin,
                [p for _, p, _ in group],
                cols,
                rows,
                sheet_path,
                quality=min(args.quality, 4),
            )
            if ok:
                sheets_ok += 1
                created_sheets.append(sheet_path)
                sheet_entries.append({
                    "file": sheet_name,
                    "blocks": [b.index for b, _, _ in group],
                    "start_block": first_idx,
                    "end_block": last_idx,
                    "timestamps": [st for _, _, st in group],
                    "verified": args.verify_scenes,
                })
                ids = ", ".join(f"{b.index:04d}" for b, _, _ in group)
                print(f"[Grid {sheets_ok}] {sheet_name} ({len(group)} ảnh) :: {ids}")
            else:
                sheets_fail += 1
                print(f"[Grid lỗi] {sheet_name}: {err}", file=sys.stderr)

        if not args.keep_frames and sheets_ok > 0 and sheets_fail == 0:
            for _, frame_path, _ in succeeded_items:
                if frame_path.is_file():
                    frame_path.unlink()

        if sheet_entries:
            manifest_path = write_frames_manifest(
                output_dir, is_partial, "grid", grid, args.smart, effective_keyframes, sheet_entries, manifest_scenes
            )
            print(f"Manifest: {manifest_path}")

        elapsed = time.perf_counter() - t0
        total_bytes = sum(f.stat().st_size for f in created_sheets if f.is_file())
        print(
            f"Hoàn tất: {len(succeeded_items)} frame -> {sheets_ok} ảnh lưới "
            f"({total_bytes // 1024} KB), {failed} frame lỗi, {sheets_fail} lưới lỗi "
            f"({elapsed:.1f}s)."
        )
        return 0 if sheets_ok > 0 else 1

    frame_entries = [
        {"file": p.name, "block": b.index, "timestamp": st}
        for b, p, st in succeeded_items
    ]
    manifest_path = write_frames_manifest(
        output_dir, is_partial, "frames", None, args.smart, effective_keyframes, frame_entries, manifest_scenes
    )
    print(f"Manifest: {manifest_path}")
    total_bytes = sum(p.stat().st_size for _, p, _ in succeeded_items)
    print(
        f"Hoàn tất: {len(succeeded_items)} ảnh thành công ({total_bytes // 1024} KB), "
        f"{failed} ảnh lỗi ({elapsed:.1f}s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
