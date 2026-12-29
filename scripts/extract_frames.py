#!/usr/bin/env python3
"""Trích xuất ảnh JPEG nhẹ từ file .mkv tại mốc thời gian các block phụ đề .srt."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TIMESTAMP_RE = re.compile(
    r"^(\d+:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d+:\d{2}:\d{2}[,.]\d{3})"
)


@dataclass
class SubtitleBlock:
    index: int
    start_time: str  # Định dạng HH:MM:SS.mmm dùng cho ffmpeg -ss
    text: str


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
        text = "\n".join(lines[2:]).strip()
        blocks.append(SubtitleBlock(index=block_index, start_time=start_time, text=text))

    return blocks


def clean_stale_frames(output_dir: Path) -> None:
    """Xóa các ảnh frame_*.jpg cũ trong temp_frames để tránh lẫn với lần chạy trước."""
    for old_frame in output_dir.glob("frame_*.jpg"):
        if old_frame.is_file():
            old_frame.unlink()


def extract_frame(
    ffmpeg_bin: str,
    mkv_path: Path,
    start_time: str,
    output_path: Path,
) -> tuple[bool, str]:
    """Chụp 1 frame JPEG nhẹ tại mốc start_time bằng ffmpeg."""
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        start_time,
        "-i",
        str(mkv_path),
        "-frames:v",
        "1",
        "-vf",
        "scale=640:-1",
        "-q:v",
        "5",
        str(output_path),
    ]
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
        return False, "không tạo được file ảnh (có thể mốc thời gian vượt quá độ dài video)"
    return True, ""


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("step phải là số nguyên dương.") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("step phải >= 1.")
    return parsed


def build_parser() -> argparse.ArgumentParser:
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
    return parser


def main() -> int:
    configure_utf8_console()
    args = build_parser().parse_args()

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

    blocks = parse_srt(srt_path)
    if not blocks:
        print(f"Lỗi: Không parse được block phụ đề nào từ: {srt_path}", file=sys.stderr)
        return 1

    selected = blocks[::step]
    output_dir = (Path.cwd() / "temp_frames").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_stale_frames(output_dir)

    print(f"Video: {mkv_path}")
    print(f"SRT: {srt_path}")
    print(f"Tổng số block: {len(blocks)} | step={step} | Số ảnh cần trích xuất: {len(selected)}")
    print(f"Thư mục đầu ra: {output_dir}")

    succeeded = 0
    failed = 0

    for pos, block in enumerate(selected, start=1):
        frame_name = f"frame_{block.index:04d}.jpg"
        frame_path = output_dir / frame_name
        ok, err = extract_frame(ffmpeg_bin, mkv_path, block.start_time, frame_path)
        preview = " | ".join(line.strip() for line in block.text.splitlines() if line.strip())
        if len(preview) > 60:
            preview = preview[:57] + "..."

        if ok:
            succeeded += 1
            print(f"[{pos}/{len(selected)}] Block {block.index:04d} @ {block.start_time} -> {frame_name} :: {preview}")
        else:
            failed += 1
            print(
                f"[{pos}/{len(selected)}] Lỗi ở block {block.index:04d} @ {block.start_time}: {err}",
                file=sys.stderr,
            )

    print(f"Hoàn tất: {succeeded} ảnh thành công, {failed} ảnh lỗi.")
    return 0 if succeeded > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
