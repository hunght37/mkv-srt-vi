#!/usr/bin/env python3
"""Delete extracted *.eng.srt files for completed episodes, strip SDH subtitle
tracks from their source MKVs, mux the matching *.vi.srt as the default
Vietnamese subtitle track, and write the new MKVs to the output directory.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SDH_NAME_RE = re.compile(
    r"(?:^|[\s._\-\[\(])(sdh|hi|hearing[\s._-]?impaired|cc|captioned|deaf)(?:$|[\s._\-\]\)])",
    re.IGNORECASE,
)


def find_mkvmerge() -> str:
    found = shutil.which("mkvmerge")
    if found:
        return found
    fallbacks = (
        Path.home() / "AppData/Local/Programs/MKVToolNix/mkvtoolnix/mkvmerge.exe",
        Path.home() / "AppData/Local/Programs/MKVToolNix/mkvmerge.exe",
        Path(r"C:\Program Files\MKVToolNix\mkvmerge.exe"),
        Path(r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe"),
    )
    for candidate in fallbacks:
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError("Không tìm thấy mkvmerge trong PATH hoặc thư mục cài MKVToolNix.")


def identify_mkv(mkvmerge: str, mkv_path: Path) -> dict:
    proc = subprocess.run(
        [mkvmerge, "-J", str(mkv_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return json.loads(proc.stdout)


def is_sdh_track(track: dict) -> bool:
    if track.get("type") != "subtitles":
        return False
    props = track.get("properties") or {}
    if props.get("hearing_impaired_flag") in (True, 1, "1"):
        return True
    name = str(props.get("track_name") or "")
    return bool(SDH_NAME_RE.search(name))


def split_subtitle_tracks(info: dict) -> tuple[list[int], list[int]]:
    keep_ids: list[int] = []
    sdh_ids: list[int] = []
    for track in info.get("tracks") or []:
        if track.get("type") != "subtitles":
            continue
        tid = int(track["id"])
        if is_sdh_track(track):
            sdh_ids.append(tid)
        else:
            keep_ids.append(tid)
    return keep_ids, sdh_ids


def configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def find_targets(
    src_dir: Path,
    pattern: str,
    recursive: bool,
    out_dir: Path | None = None,
) -> list[tuple[Path, Path, Path]]:
    mkv_files = sorted(src_dir.rglob(pattern) if recursive else src_dir.glob(pattern))
    out_resolved = out_dir.resolve() if out_dir is not None else None
    src_resolved = src_dir.resolve()
    skip_out_dir = out_resolved is not None and out_resolved != src_resolved
    targets: list[tuple[Path, Path, Path]] = []
    for mkv in mkv_files:
        if not mkv.is_file():
            continue
        if skip_out_dir:
            try:
                mkv.resolve().relative_to(out_resolved)
                continue
            except ValueError:
                pass
        vi_srt = mkv.with_suffix(".vi.srt")
        if vi_srt.is_file() and vi_srt.stat().st_size > 0:
            eng_srt = mkv.with_suffix(".eng.srt")
            targets.append((mkv, vi_srt, eng_srt))
    return targets


def format_track_summary(info: dict) -> str:
    parts = []
    for t in info.get("tracks") or []:
        props = t.get("properties") or {}
        lang = props.get("language") or "und"
        name = props.get("track_name") or ""
        default_flag = "default" if props.get("default_track") else ""
        label = f"{t['id']}:{t['type']}({lang}"
        if name:
            label += f",{name}"
        if default_flag:
            label += f",{default_flag}"
        label += ")"
        parts.append(label)
    return " | ".join(parts)


def main() -> int:
    configure_utf8_console()
    parser = argparse.ArgumentParser(
        description="Xóa file .eng.srt đã tách, gỡ track SDH và mux .vi.srt vào file MKV mới."
    )
    parser.add_argument("--src-dir", type=Path, default=Path.cwd(), help="Thư mục chứa MKV và SRT (mặc định: thư mục hiện tại)")
    parser.add_argument("--out-dir", type=Path, default=None, help="Thư mục xuất MKV mới (mặc định: <src-dir>/mux)")
    parser.add_argument("--glob", default="*.mkv", help="Mẫu file MKV (mặc định: *.mkv)")
    parser.add_argument("--recursive", action="store_true", help="Quét cả thư mục con")
    parser.add_argument("--track-name", default="Tiếng Việt", help="Tên track phụ đề Việt (mặc định: Tiếng Việt)")
    parser.add_argument("--keep-eng-srt", action="store_true", help="Giữ lại file .eng.srt thay vì xóa")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ xem trước, không xóa và không mux")
    args = parser.parse_args()

    out_dir = args.out_dir if args.out_dir is not None else args.src_dir / "mux"
    try:
        mkvmerge = find_mkvmerge()
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not args.src_dir.is_dir():
        print(f"[ERROR] Thư mục nguồn không tồn tại: {args.src_dir}", file=sys.stderr)
        return 1

    targets = find_targets(args.src_dir, args.glob, args.recursive, out_dir=out_dir)
    if not targets:
        print("[INFO] Không tìm thấy cặp .mkv + .vi.srt hợp lệ.")
        return 0

    print(f"mkvmerge: {mkvmerge}")
    print(f"Nguồn: {args.src_dir} | Đích: {out_dir} | Số tập: {len(targets)}")
    if not args.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)

    # Bước 1: Kiểm tra trước toàn bộ nguồn (chỉ xóa .eng.srt sau khi mux & xác minh đạt)
    plans: list[tuple[Path, Path, Path, list[int], list[int]]] = []
    for mkv, vi_srt, eng_srt in targets:
        info = identify_mkv(mkvmerge, mkv)
        keep_ids, sdh_ids = split_subtitle_tracks(info)
        plans.append((mkv, vi_srt, eng_srt, keep_ids, sdh_ids))

    # Bước 2: Gỡ SDH và mux .vi.srt vào thư mục đích, sau đó mới xóa .eng.srt tương ứng
    deleted_count = 0
    failed: list[str] = []
    muxed_count = 0
    src_resolved = args.src_dir.resolve()
    for idx, (mkv, vi_srt, eng_srt, keep_ids, sdh_ids) in enumerate(plans, start=1):
        rel = mkv.resolve().relative_to(src_resolved) if args.recursive else Path(mkv.name)
        out_mkv = out_dir / rel
        if out_mkv.resolve() == mkv.resolve():
            print(f"  [FAIL] File đầu ra trùng với file nguồn: {out_mkv}", file=sys.stderr)
            failed.append(mkv.name)
            continue

        cmd = [mkvmerge, "-o", str(out_mkv)]
        if keep_ids:
            cmd += ["--subtitle-tracks", ",".join(str(tid) for tid in keep_ids)]
            for tid in keep_ids:
                cmd += ["--default-track-flag", f"{tid}:no"]
        elif sdh_ids:
            cmd += ["--no-subtitles"]

        cmd += [
            str(mkv),
            "--language", "0:vie",
            "--track-name", f"0:{args.track_name}",
            "--default-track-flag", "0:yes",
            "--sub-charset", "0:UTF-8",
            str(vi_srt),
        ]

        print(f"\n[{idx}/{len(plans)}] {rel}")
        print(f"  Bỏ SDH track: {sdh_ids or 'không có'} | Giữ sub gốc: {keep_ids or 'không có'} | Thêm: {vi_srt.name}")
        if args.dry_run:
            print(f"  [DRY-RUN] Sẽ xuất: {out_mkv}")
            if not args.keep_eng_srt and eng_srt.is_file():
                print(f"  [DRY-RUN] Sẽ xóa sau mux: {eng_srt.name} ({eng_srt.stat().st_size} B)")
                deleted_count += 1
            continue

        out_mkv.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode >= 2 or not out_mkv.is_file() or out_mkv.stat().st_size == 0:
            if out_mkv.exists():
                out_mkv.unlink(missing_ok=True)
            print(f"  [FAIL] mkvmerge exit={proc.returncode}")
            if proc.stdout.strip():
                print(proc.stdout.strip())
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr)
            failed.append(mkv.name)
            continue

        out_info = identify_mkv(mkvmerge, out_mkv)
        _, out_sdh = split_subtitle_tracks(out_info)
        if out_sdh:
            out_mkv.unlink(missing_ok=True)
            print(f"  [FAIL] Vẫn còn track SDH trong file đầu ra: {out_sdh}")
            failed.append(mkv.name)
            continue

        warn_tag = " (có cảnh báo mkvmerge)" if proc.returncode == 1 else ""
        print(f"  [OK]{warn_tag} {out_mkv} ({out_mkv.stat().st_size:,} B)")
        print(f"  Tracks: {format_track_summary(out_info)}")
        if not args.keep_eng_srt and eng_srt.is_file():
            size = eng_srt.stat().st_size
            eng_srt.unlink()
            print(f"  [DELETED] {eng_srt.name} ({size} B)")
            deleted_count += 1
        muxed_count += 1

    print(
        f"\nHoàn tất: xóa {deleted_count} file .eng.srt | mux thành công {muxed_count}/{len(plans)} file"
        + (f" | lỗi: {len(failed)} ({', '.join(failed)})" if failed else "")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
