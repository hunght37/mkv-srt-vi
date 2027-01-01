#!/usr/bin/env python3
"""Tạo file .eng.srt sạch từ track SDH (nếu .mkv không có track eng thường)
và dọn sạch file .sdh.srt tạm sau khi dịch xong.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import srt_tool  # noqa: E402

SDH_TITLE_RE = re.compile(
    r"\b(sdh|cc|hi|hearing[\s_-]*impaired|captioned|deaf)\b",
    re.I,
)
EXCLUDED_SUB_RE = re.compile(r"\b(forced|commentary)\b", re.I)

# Khối chú thích âm thanh / hành động SDH trong [...] hoặc (...)
BRACKET_CUE_RE = re.compile(r"\[[^\]]*\]\s*:?", re.S)
PAREN_SPEAKER_RE = re.compile(r"\([^()\n]{1,40}\)\s*:")
SDH_PAREN_KEYWORD_RE = re.compile(
    r"(?:"
    r"\b(?:sigh|gasp|cough|laugh|chuckl|giggl|pant|groan|grunt|sob|cry|cries|crying|sniff|"
    r"whisper|mutter|murmur|shout|yell|scream|shriek|cheer|applau|clap|boo|music|song|"
    r"sing|hum|whistl|beat|drum|guitar|piano|speak|talk|continu|translat|"
    r"door|phone|ring|buzz|beep|siren|alarm|monitor|engine|gun|shot|water|splash|"
    r"footstep|silence|pause|exhal|inhal|clear(?:s|ing)?\s+throat|breath|labo(?:u)?red|"
    r"huff|scoff|snort|snicker|stammer|stutter|yawn|moan|retch|vomit|gag|spit|kiss|hug|"
    r"wheez|shiv|static|indistinct|inaudible|overlapping|distant|echo|faint|"
    r"soft|loud|dramatic|tense|nervous|weak|heav|quiet|muffled|distorted|off-?screen|"
    r"o\.s\.|v\.o\.|arabic|french|spanish|syrian|foreign\s+language|conversation|"
    r"subtitle|caption|pa\s+system|intercom|narrator|voiceover|flashback|chatter|"
    r"clatter|thud|bang|crash|boom|click|slam|knock|creak|heartbeat|flatline|ventilator|"
    r"tires|screech|honk|horn|glass|shatter|thunder|rain|wind|bark|gulp|swallow|chok)\w*|"
    r"^(?:in\s+[a-z]+|on\s+(?:tv|radio|phone|pa|intercom|speaker|monitor|screen|video)|"
    r"over\s+(?:pa|phone|radio|intercom|speaker))"
    r")",
    re.I,
)
PAREN_CUE_RE = re.compile(r"\(([^()]*)\)", re.S)

# Nhãn tên người nói SDH đầu dòng: "BASHIR:", "DR. BISHOP:", "MAN #1:", "WOMAN (on phone):"
SPEAKER_PREFIX_RE = re.compile(
    r"^((?:<i>\s*)?(?:-\s*)?)"
    r"([A-Z][A-Z0-9 .'\-#]{1,32}|(?:Dr|Mr|Mrs|Ms)\.\s+[A-Z][a-zA-Z'\-]+|"
    r"(?:Man|Woman|Boy|Girl|Doctor|Nurse|Paramedic|Officer|Reporter|Narrator|Voice|All|Both|Crowd)(?:\s+\d+)?)"
    r":\s*",
)
NON_SPEAKER_LABELS = frozenset({"HTTP", "HTTPS", "AM", "PM", "STAT", "RE", "PS", "NOTE", "TIME", "DATE"})
EXTRA_CREDIT_RE = re.compile(
    r"synced\s+and\s+corrected|subtitles\s+by|caption(?:ing|ed)\s+(?:by|sponsored)|"
    r"www\.|\.com/|\.org/|\.net/|addic7ed|opensubtitles|subscene|difuze|sdh\s+by",
    re.I,
)
LEADING_DASH_RE = re.compile(r"^((?:<i>)?\s*)-\s+")


def is_sdh_stream(stream: dict) -> bool:
    codec = str(stream.get("codec_name") or "").lower()
    lang = str((stream.get("tags") or {}).get("language") or "").lower()
    title = str((stream.get("tags") or {}).get("title") or "")
    disp = stream.get("disposition") or {}
    if codec not in srt_tool.TEXT_SUB_CODECS or lang not in srt_tool.ENG_LANGS:
        return False
    if disp.get("forced") == 1 or EXCLUDED_SUB_RE.search(title):
        return False
    return disp.get("hearing_impaired") == 1 or bool(SDH_TITLE_RE.search(title))


def is_clean_eng_stream(stream: dict) -> bool:
    codec = str(stream.get("codec_name") or "").lower()
    lang = str((stream.get("tags") or {}).get("language") or "").lower()
    title = str((stream.get("tags") or {}).get("title") or "")
    disp = stream.get("disposition") or {}
    if codec not in srt_tool.TEXT_SUB_CODECS or lang not in srt_tool.ENG_LANGS:
        return False
    if disp.get("forced") == 1 or disp.get("hearing_impaired") == 1:
        return False
    return not srt_tool.BAD_SUB_TITLE_RE.search(title)


def choose_stream(streams: list[dict]) -> tuple[dict | None, str]:
    """Ưu tiên track eng thường; nếu không có mới chọn track eng SDH."""
    clean = [s for s in streams if is_clean_eng_stream(s)]
    if clean:
        clean.sort(
            key=lambda s: (
                0 if str(s.get("codec_name") or "").lower() in ("subrip", "srt") else 1,
                0 if (s.get("disposition") or {}).get("default") == 1 else 1,
                int(s["index"]),
            )
        )
        return clean[0], "clean"

    sdh = [s for s in streams if is_sdh_stream(s)]
    if sdh:
        sdh.sort(
            key=lambda s: (
                0 if str(s.get("codec_name") or "").lower() in ("subrip", "srt") else 1,
                0 if (s.get("disposition") or {}).get("default") == 1 else 1,
                int(s["index"]),
            )
        )
        return sdh[0], "sdh"

    return None, "none"


def is_sdh_paren_content(inner: str, whole_line: bool) -> bool:
    s = re.sub(r"</?i>", "", inner).strip()
    if not s:
        return True
    if whole_line:
        # Cả dòng chỉ nằm trong ngoặc đơn -> rất thường là mô tả SDH
        if s.isupper() or s == s.lower() or SDH_PAREN_KEYWORD_RE.search(s):
            return True
    if SDH_PAREN_KEYWORD_RE.search(s):
        return True
    # ALL CAPS mô tả như (SIGHS), (IN ARABIC)
    if len(s) >= 3 and s.isupper() and re.search(r"[A-Z]", s):
        return True
    return False


def strip_sdh_line_tags(text: str) -> tuple[str, int, int]:
    """Xóa [...], (...), [Name]:, (Name): và nhãn SDH; trả về (text_mới, số_cue_xóa, số_label_xóa)."""
    removed_cues = 0
    removed_labels = 0
    speaker_lines_found = 0

    def _rm_bracket(m: re.Match[str]) -> str:
        nonlocal removed_cues, removed_labels
        if m.group(0).rstrip().endswith(":"):
            removed_labels += 1
        else:
            removed_cues += 1
        return " "

    cleaned = BRACKET_CUE_RE.sub(_rm_bracket, text)

    # Xử lý (Name): trước để tránh ăn nhầm sang dấu ngoặc thường, và xóa (...) SDH đa dòng trên toàn block
    def _rm_paren_speaker(m: re.Match[str]) -> str:
        nonlocal removed_labels, speaker_lines_found
        removed_labels += 1
        speaker_lines_found += 1
        return ""

    cleaned = PAREN_SPEAKER_RE.sub(_rm_paren_speaker, cleaned)

    whole_block_paren = bool(re.fullmatch(r"\s*(?:<i>\s*)?\([^()]+\)\s*(?:</i>\s*)?", cleaned, re.S))

    def _rm_block_paren(m: re.Match[str]) -> str:
        nonlocal removed_cues
        inner = m.group(1)
        if "\n" in inner:
            if is_sdh_paren_content(inner, whole_line=True):
                removed_cues += 1
                return " "
            return m.group(0)
        if is_sdh_paren_content(inner, whole_line=whole_block_paren):
            removed_cues += 1
            return " "
        return m.group(0)

    cleaned = PAREN_CUE_RE.sub(_rm_block_paren, cleaned)

    lines_out: list[tuple[str, bool]] = []
    for raw_ln in cleaned.split("\n"):
        ln = raw_ln.strip()
        if not ln:
            continue
        plain_no_it = re.sub(r"</?i>", "", ln).strip()
        if "♪" in plain_no_it:
            removed_cues += 1
            continue

        # Xóa nhãn người nói ALL-CAPS / Title: đầu dòng
        sm = SPEAKER_PREFIX_RE.match(ln)
        had_label = False
        if sm:
            label = sm.group(2).strip().upper().rstrip(".")
            if label not in NON_SPEAKER_LABELS:
                ln = sm.group(1) + ln[sm.end():]
                removed_labels += 1
                speaker_lines_found += 1
                had_label = True

        # Dọn khoảng trắng, thẻ <i> rỗng, dấu hai chấm thừa và dấu gạch nối trơ
        ln = re.sub(r"<i>\s*</i>", "", ln)
        ln = re.sub(r"<i>\s+", "<i>", ln)
        ln = re.sub(r"\s+</i>", "</i>", ln)
        ln = re.sub(r"^((?:<i>)?):\s*", r"\1", ln)
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        ln = re.sub(r"^-\s*$", "", ln).strip()
        plain_check = re.sub(r"</?i>", "", ln).strip(" -–—:;,.")
        if not plain_check:
            continue
        lines_out.append((ln, had_label))

    if not lines_out:
        return "", removed_cues, removed_labels

    # Nếu 1 block có >= 2 dòng từng có speaker prefix khác nhau -> đảm bảo chuẩn "- "
    texts = [t for t, _ in lines_out]
    if speaker_lines_found >= 2 and len(texts) >= 2:
        norm_texts = []
        for t, had_label in lines_out:
            if had_label and not re.match(r"^(?:<i>)?\s*-", t):
                t = re.sub(r"^(<i>\s*)?", r"\1- ", t, count=1)
            norm_texts.append(t)
        texts = norm_texts
    else:
        # Chỉ còn 1 người nói trong block -> bỏ dấu "- " thừa ở dòng đầu (nếu không phải hội thoại 2 dòng bắt đầu bằng "-")
        dash_lines = sum(1 for t in texts if re.match(r"^(?:<i>)?\s*-\s+", t))
        if dash_lines == 1 and re.match(r"^(?:<i>)?\s*-\s+", texts[0]):
            texts[0] = LEADING_DASH_RE.sub(r"\1", texts[0], count=1)

    joined = "\n".join(texts).strip()
    # Cân bằng lại thẻ <i> đơn giản nếu cắt cue làm lệch <i>/</i>
    opens = joined.count("<i>")
    closes = joined.count("</i>")
    if opens > closes:
        joined += "</i>" * (opens - closes)
    elif closes > opens:
        for _ in range(closes - opens):
            joined = joined.replace("</i>", "", 1)
    # Bỏ vỏ <i></i> rỗng nếu phát sinh
    joined = re.sub(r"<i>\s*</i>", "", joined).strip()
    if not re.sub(r"</?i>", "", joined).strip(" -–—:;,."):
        return "", removed_cues, removed_labels

    return joined, removed_cues, removed_labels


def clean_sdh_blocks(blocks: list[srt_tool.SrtBlock]) -> tuple[list[srt_tool.SrtBlock], dict[str, int]]:
    stats = {
        "in_blocks": len(blocks),
        "out_blocks": 0,
        "dropped_empty_or_sdh": 0,
        "dropped_credits": 0,
        "dropped_music": 0,
        "removed_cues": 0,
        "removed_labels": 0,
    }
    out: list[srt_tool.SrtBlock] = []
    for b in blocks:
        plain = srt_tool.strip_tags(b.text)
        if srt_tool.CREDIT_RE.search(plain) or EXTRA_CREDIT_RE.search(plain):
            stats["dropped_credits"] += 1
            continue
        if srt_tool.is_pure_music(b.text):
            stats["dropped_music"] += 1
            continue
        cleaned, cues, labels = strip_sdh_line_tags(b.text)
        stats["removed_cues"] += cues
        stats["removed_labels"] += labels
        if not cleaned:
            stats["dropped_empty_or_sdh"] += 1
            continue
        out.append(srt_tool.SrtBlock(len(out) + 1, b.start_ms, b.end_ms, cleaned))

    stats["out_blocks"] = len(out)
    return out, stats


def extract_stream(ffmpeg: str, mkv_path: Path, stream_index: int, out_srt: Path, codec: str = "") -> None:
    sub_codec = "copy" if codec.lower() in ("subrip", "srt") else "srt"
    cmd = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(mkv_path),
        "-map", f"0:{stream_index}",
        "-c:s", sub_codec,
        str(out_srt),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not out_srt.is_file() or out_srt.stat().st_size == 0:
        out_srt.unlink(missing_ok=True)
        raise RuntimeError(f"Không tách được stream={stream_index} từ {mkv_path.name}: {proc.stderr.strip()}")


def process_mkv(
    ffmpeg: str,
    mkv_path: Path,
    out_eng: Path | None,
    delete_sdh_now: bool,
    dry_run: bool,
) -> int:
    streams = srt_tool.probe_subtitle_streams(mkv_path)
    chosen, kind = choose_stream(streams)
    if chosen is None:
        print(f"[FAIL] {mkv_path.name}: không tìm thấy track eng thường hay SDH dạng text.", file=sys.stderr)
        return 1

    target_eng = out_eng if out_eng is not None else mkv_path.with_suffix(".eng.srt")
    idx = int(chosen["index"])

    codec = str(chosen.get("codec_name") or "")
    if kind == "clean":
        print(f"[CLEAN ENG] {mkv_path.name} :: chọn {srt_tool.stream_label(chosen)} -> {target_eng.name}")
        if not dry_run:
            target_eng.parent.mkdir(parents=True, exist_ok=True)
            extract_stream(ffmpeg, mkv_path, idx, target_eng, codec)
        return 0

    sdh_path = (
        target_eng.parent / (mkv_path.stem + ".sdh.srt")
        if delete_sdh_now
        else mkv_path.with_suffix(".sdh.srt")
    )
    print(f"[SDH->ENG]  {mkv_path.name} :: không có eng thường, dùng {srt_tool.stream_label(chosen)}")
    if dry_run:
        print(f"  [DRY-RUN] Sẽ tách tạm {sdh_path.name} -> làm sạch thành {target_eng.name}")
        if delete_sdh_now:
            print(f"  [DRY-RUN] Sẽ xóa ngay {sdh_path.name}")
        return 0

    target_eng.parent.mkdir(parents=True, exist_ok=True)
    try:
        extract_stream(ffmpeg, mkv_path, idx, sdh_path, codec)
        if chosen.get("start_time") is not None:
            sub_ms = srt_tool._parse_sec_ms(chosen.get("start_time"))
            if sub_ms is not None and abs(sub_ms) > 20:
                print(
                    f"  [WARN] Track SDH có start_time={chosen.get('start_time')}s ({sub_ms:+d}ms). "
                    f"Kiểm tra đồng bộ với video bằng `sync-check` trước khi dịch!",
                    file=sys.stderr,
                )
        blocks, _, _ = srt_tool.read_srt(sdh_path)
        cleaned, stats = clean_sdh_blocks(blocks)
        if not cleaned:
            print(f"[FAIL] {mkv_path.name}: sau khi lọc SDH không còn dòng thoại nào.", file=sys.stderr)
            return 1
        srt_tool.write_srt(target_eng, cleaned)
        print(
            f"  -> {target_eng.name}: {stats['in_blocks']} -> {stats['out_blocks']} block "
            f"(bỏ {stats['dropped_empty_or_sdh']} SDH rỗng, {stats['dropped_music']} nhạc, {stats['dropped_credits']} credit; "
            f"lọc {stats['removed_cues']} cue, {stats['removed_labels']} nhãn người nói)"
        )
        return 0
    finally:
        if delete_sdh_now and sdh_path.is_file():
            sz = sdh_path.stat().st_size
            sdh_path.unlink()
            print(f"  [DELETED] {sdh_path.name} ({sz} B)")


def process_sdh_file(sdh_path: Path, out_eng: Path | None, delete_sdh_now: bool, dry_run: bool) -> int:
    if sdh_path.name.lower().endswith(".sdh.srt"):
        default_eng = sdh_path.with_name(sdh_path.name[:-8] + ".eng.srt")
    else:
        default_eng = sdh_path.with_suffix(".eng.srt")
    target_eng = out_eng if out_eng is not None else default_eng

    if dry_run:
        print(f"[DRY-RUN] Sẽ làm sạch {sdh_path.name} -> {target_eng.name}")
        return 0

    blocks, _, _ = srt_tool.read_srt(sdh_path)
    cleaned, stats = clean_sdh_blocks(blocks)
    if not cleaned:
        print(f"[FAIL] {sdh_path.name}: sau khi lọc SDH không còn dòng thoại nào.", file=sys.stderr)
        return 1
    srt_tool.write_srt(target_eng, cleaned)
    print(
        f"[SDH->ENG] {sdh_path.name} -> {target_eng.name}: {stats['in_blocks']} -> {stats['out_blocks']} block "
        f"(bỏ {stats['dropped_empty_or_sdh']} SDH rỗng, {stats['dropped_music']} nhạc, {stats['dropped_credits']} credit; "
        f"lọc {stats['removed_cues']} cue, {stats['removed_labels']} nhãn người nói)"
    )
    if delete_sdh_now and sdh_path.resolve() != target_eng.resolve():
        sz = sdh_path.stat().st_size
        sdh_path.unlink()
        print(f"  [DELETED] {sdh_path.name} ({sz} B)")
    return 0


def cleanup_sdh(target: Path, recursive: bool, require_vi: bool, dry_run: bool) -> int:
    if target.is_file():
        candidates = [target]
    elif target.is_dir():
        candidates = sorted(target.rglob("*.sdh.srt") if recursive else target.glob("*.sdh.srt"))
    else:
        print(f"[ERROR] Không tìm thấy đường dẫn: {target}", file=sys.stderr)
        return 1

    deleted = 0
    skipped = 0
    for sdh in candidates:
        if not sdh.is_file():
            continue
        if require_vi and sdh.name.lower().endswith(".sdh.srt"):
            vi_path = sdh.with_name(sdh.name[:-8] + ".vi.srt")
            if not (vi_path.is_file() and vi_path.stat().st_size > 0):
                print(f"[SKIP] {sdh.name}: chưa có {vi_path.name}")
                skipped += 1
                continue
        sz = sdh.stat().st_size
        if dry_run:
            print(f"[DRY-RUN] Sẽ xóa: {sdh.name} ({sz} B)")
        else:
            sdh.unlink()
            print(f"[DELETED] {sdh.name} ({sz} B)")
        deleted += 1

    print(f"Hoàn tất dọn SDH: xóa {deleted} file | bỏ qua {skipped} file.")
    return 0


def main() -> int:
    srt_tool.configure_utf8_console()
    parser = argparse.ArgumentParser(
        description="Nếu .mkv không có phụ đề eng thường, tự tách SDH -> làm sạch thành .eng.srt; hỗ trợ xóa .sdh.srt sau khi dịch xong."
    )
    parser.add_argument("target", type=Path, help="File .mkv, file .sdh.srt hoặc thư mục chứa .mkv/.sdh.srt")
    parser.add_argument("--out", type=Path, default=None, help="Đường dẫn file .eng.srt đầu ra (chỉ dùng cho 1 file)")
    parser.add_argument("--recursive", action="store_true", help="Quét cả thư mục con")
    parser.add_argument("--delete-sdh-now", action="store_true", help="Xóa ngay .sdh.srt sau khi tạo xong .eng.srt")
    parser.add_argument("--cleanup-sdh", action="store_true", help="Chỉ dọn xóa các file *.sdh.srt đã tách")
    parser.add_argument("--require-vi", action="store_true", help="Khi --cleanup-sdh, chỉ xóa .sdh.srt nếu đã có .vi.srt tương ứng")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ xem trước, không tách/ghi/xóa file")
    args = parser.parse_args()

    target = args.target.expanduser().resolve()
    if args.cleanup_sdh:
        return cleanup_sdh(target, args.recursive, args.require_vi, args.dry_run)

    if not target.exists():
        print(f"[ERROR] Không tìm thấy đường dẫn: {target}", file=sys.stderr)
        return 1

    if target.is_file() and target.suffix.lower() == ".srt":
        return process_sdh_file(target, args.out, args.delete_sdh_now, args.dry_run)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg and not args.dry_run:
        print("[ERROR] Không tìm thấy ffmpeg trong PATH.", file=sys.stderr)
        return 1

    if target.is_file():
        return process_mkv(ffmpeg or "ffmpeg", target, args.out, args.delete_sdh_now, args.dry_run)

    if args.out is not None:
        print("[ERROR] Không dùng --out khi truyền vào thư mục.", file=sys.stderr)
        return 1

    mkv_files = sorted(target.rglob("*.mkv") if args.recursive else target.glob("*.mkv"))
    if not mkv_files:
        print(f"[INFO] Không tìm thấy file .mkv trong {target}")
        return 0

    failed = 0
    for mkv in mkv_files:
        rc = process_mkv(ffmpeg or "ffmpeg", mkv, None, args.delete_sdh_now, args.dry_run)
        if rc != 0:
            failed += 1
    print(f"\nTổng kết: thành công {len(mkv_files) - failed}/{len(mkv_files)} file" + (f" | lỗi {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
