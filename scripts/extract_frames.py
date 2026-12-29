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


def select_smart_blocks(
    blocks: list[SubtitleBlock],
    gap_threshold_ms: int = 1500,
    dense_step: int = 5,
) -> list[SubtitleBlock]:
    """Chọn mốc chụp thông minh theo khoảng lặng chuyển cảnh.

    - Luôn chụp block đầu tiên.
    - Bắt buộc chụp ngay khi khoảng nghỉ từ block trước >= gap_threshold_ms.
    - Trong cùng cảnh thoại dồn dập, giãn thưa theo dense_step để tránh ô trùng lặp.
    """
    if not blocks:
        return []
    selected = [blocks[0]]
    since_last = 0
    for prev, cur in zip(blocks, blocks[1:]):
        gap_ms = cur.start_ms - prev.end_ms
        since_last += 1
        if gap_ms >= gap_threshold_ms or since_last >= dense_step:
            selected.append(cur)
            since_last = 0
    return selected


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
) -> tuple[bool, str]:
    """Chụp 1 frame JPEG nhẹ tại mốc block.start_time bằng ffmpeg."""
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
            block.start_time,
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
    return parser


def write_frames_manifest(
    output_dir: Path,
    is_partial: bool,
    mode: str,
    grid: tuple[int, int] | None,
    smart: bool,
    keyframes_only: bool,
    new_entries: list[dict],
) -> Path:
    """Ghi (hoặc hợp nhất khi zoom partial) manifest frames_map.json ánh xạ ảnh -> block."""
    manifest_path = output_dir / "frames_map.json"
    key = "sheets" if mode == "grid" else "frames"
    data: dict = {
        "mode": mode,
        "grid": f"{grid[0]}x{grid[1]}" if grid else None,
        "smart": smart,
        "keyframes_only": keyframes_only,
        "sheets": [],
        "frames": [],
    }
    if is_partial and manifest_path.is_file():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                data["sheets"] = list(existing.get("sheets") or [])
                data["frames"] = list(existing.get("frames") or [])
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

    if args.smart:
        selected = select_smart_blocks(
            filtered,
            gap_threshold_ms=args.gap_threshold,
            dense_step=args.dense_step,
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
    is_partial = args.start_block is not None or args.end_block is not None
    if is_partial:
        print("Chế độ trích xuất theo khoảng block: giữ nguyên ảnh cũ trong thư mục đầu ra.")
    else:
        clean_stale_outputs(output_dir)

    grid: tuple[int, int] | None = args.grid
    width = args.width if args.width is not None else (320 if grid else 640)
    font_file = find_font_file() if (grid and not args.no_label) else None
    if grid and not args.no_label and not font_file:
        print("Cảnh báo: Không tìm thấy font hệ thống, ảnh lưới sẽ không có nhãn text.", file=sys.stderr)

    print(f"Video: {mkv_path}")
    print(f"SRT: {srt_path}")
    extra = f" | bỏ qua nhạc/credit={skipped_non_dialogue}" if skipped_non_dialogue else ""
    mode_info = f" | grid={grid[0]}x{grid[1]}" if grid else ""
    sel_info = (
        f"smart(gap>={args.gap_threshold}ms, dense={args.dense_step})"
        if args.smart
        else f"step={step}"
    )
    kf_info = " | keyframes-only" if args.keyframes_only else ""
    print(
        f"Tổng số block: {len(all_blocks)}{extra} | {sel_info}{kf_info} | "
        f"width={width}px | workers={args.workers}{mode_info} | Cần trích xuất: {len(selected)}"
    )
    print(f"Thư mục đầu ra: {output_dir}")

    results_by_pos: dict[int, tuple[SubtitleBlock, Path, bool, str]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        future_map = {}
        for pos, block in enumerate(selected):
            frame_name = f"frame_{block.index:04d}.jpg"
            frame_path = output_dir / frame_name
            label = f"#{block.index:04d} {block.start_time[:8]}" if (grid and not args.no_label) else None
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
                args.keyframes_only,
            )
            future_map[fut] = (pos, block, frame_path)

        for fut in as_completed(future_map):
            pos, block, frame_path = future_map[fut]
            ok, err = fut.result()
            results_by_pos[pos] = (block, frame_path, ok, err)

    succeeded_items: list[tuple[SubtitleBlock, Path]] = []
    failed = 0
    for pos in range(len(selected)):
        block, frame_path, ok, err = results_by_pos[pos]
        if ok:
            succeeded_items.append((block, frame_path))
            if not grid:
                preview = " | ".join(line.strip() for line in block.text.splitlines() if line.strip())
                if len(preview) > 60:
                    preview = preview[:57] + "..."
                print(
                    f"[{pos + 1}/{len(selected)}] Block {block.index:04d} "
                    f"@ {block.start_time} -> {frame_path.name} :: {preview}"
                )
        else:
            failed += 1
            print(
                f"[{pos + 1}/{len(selected)}] Lỗi ở block {block.index:04d} @ {block.start_time}: {err}",
                file=sys.stderr,
            )

    if not succeeded_items:
        print(f"Hoàn tất: 0 ảnh thành công, {failed} ảnh lỗi.", file=sys.stderr)
        return 1

    elapsed = time.perf_counter() - t0

    if grid:
        cols, rows = grid
        per_sheet = cols * rows
        sheets_ok = 0
        sheets_fail = 0
        created_sheets: list[Path] = []
        sheet_entries: list[dict] = []
        for start in range(0, len(succeeded_items), per_sheet):
            group = succeeded_items[start : start + per_sheet]
            first_idx = group[0][0].index
            last_idx = group[-1][0].index
            sheet_name = f"grid_{first_idx:04d}_{last_idx:04d}.jpg"
            sheet_path = output_dir / sheet_name
            ok, err = build_grid_sheet(
                ffmpeg_bin,
                [p for _, p in group],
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
                    "blocks": [b.index for b, _ in group],
                    "start_block": first_idx,
                    "end_block": last_idx,
                    "timestamps": [b.start_time for b, _ in group],
                })
                ids = ", ".join(f"{b.index:04d}" for b, _ in group)
                print(f"[Grid {sheets_ok}] {sheet_name} ({len(group)} ảnh) :: {ids}")
            else:
                sheets_fail += 1
                print(f"[Grid lỗi] {sheet_name}: {err}", file=sys.stderr)

        if not args.keep_frames and sheets_ok > 0 and sheets_fail == 0:
            for _, frame_path in succeeded_items:
                if frame_path.is_file():
                    frame_path.unlink()

        if sheet_entries:
            manifest_path = write_frames_manifest(
                output_dir, is_partial, "grid", grid, args.smart, args.keyframes_only, sheet_entries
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
        {"file": p.name, "block": b.index, "timestamp": b.start_time}
        for b, p in succeeded_items
    ]
    manifest_path = write_frames_manifest(
        output_dir, is_partial, "frames", None, args.smart, args.keyframes_only, frame_entries
    )
    print(f"Manifest: {manifest_path}")
    total_bytes = sum(p.stat().st_size for _, p in succeeded_items)
    print(
        f"Hoàn tất: {len(succeeded_items)} ảnh thành công ({total_bytes // 1024} KB), "
        f"{failed} ảnh lỗi ({elapsed:.1f}s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
