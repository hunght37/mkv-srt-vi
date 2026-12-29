#!/usr/bin/env python3
"""Bộ công cụ xử lý & kiểm tra phụ đề .srt cho skill mkv-srt-vi (chỉ dùng thư viện chuẩn + ffmpeg)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

TIMESTAMP_LINE_RE = re.compile(
    r"^(\d+:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d+:\d{2}:\d{2}[,.]\d{3})"
)
CREDIT_RE = re.compile(
    r"captioning sponsored by|captioned by|media access group|wgbh\.org|access\.wgbh\.org|subtitles by",
    re.I,
)
TEXT_SUB_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"})
ENG_LANGS = frozenset({"eng", "en", "en-us", "en-gb"})
BAD_SUB_TITLE_RE = re.compile(
    r"\b(sdh|cc|hi|hearing[\s_-]*impaired|captioned|deaf|forced|commentary)\b",
    re.I,
)
TERMINAL_RE = re.compile(r'(?<!\.)[.?!](?:["”\']|</i>)*\s+[A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ"\'“]')
ABBREV_END_RE = re.compile(
    r"(?:^|[\s(\"'“])(?:st|dr|mr|mrs|ms|jr|sr|prof|gen|sen|rep|gov|lt|col|maj|capt|sgt|rev|vs|etc|no|vol|fig|u\.s|u\.k|a\.m|p\.m|tp|ts|ths|pgs|gs)\.$",
    re.I,
)
INITIAL_END_RE = re.compile(r"(?:^|[\s(\"'“])[A-Z]\.$")
PROTECTED_PHRASES: tuple[str, ...] = ()
SPEC_TERM_SECTION_RE = re.compile(r"(thuật ngữ|tên riêng|quy ước)", re.I)
FENCED_TERMS_RE = re.compile(r"```protected-terms\s*\n(.*?)```", re.S | re.I)
BREAK_WORDS = frozenset({
    "nhưng", "mà", "nên", "vì", "để", "khi", "và", "hoặc", "rằng", "nếu",
    "của", "tại", "trong", "với", "về", "cho", "từ", "lúc", "trước", "sau",
    "thì", "đã", "sẽ", "mới", "vẫn", "chứ", "tuy", "rồi", "đến", "hỏi",
})


@dataclass
class SrtBlock:
    index: int
    start_ms: int
    end_ms: int
    text: str


def configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def parse_ms(ts: str) -> int:
    h, m, s, ms = map(int, re.split(r"[:.,]", ts.strip()))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def fmt_ms(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def strip_tags(text: str) -> str:
    return re.sub(r"</?i>", "", text)


def read_srt(path: Path) -> tuple[list[SrtBlock], bool, int]:
    """Trả về (blocks, has_bom, bare_lf_count)."""
    raw_bytes = path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    try:
        raw_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("cp1252")
    bare_lf = raw_text.replace("\r\n", "").count("\n")
    norm = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not norm:
        return [], has_bom, bare_lf

    blocks: list[SrtBlock] = []
    for chunk in re.split(r"\n[ \t]*\n+", norm):
        lines = chunk.split("\n")
        if len(lines) < 2:
            continue
        try:
            idx = int(lines[0].strip())
        except ValueError:
            continue
        m = TIMESTAMP_LINE_RE.match(lines[1].strip())
        if not m:
            continue
        s_ms = parse_ms(m.group(1))
        e_ms = parse_ms(m.group(2))
        text = "\n".join(lines[2:]).strip()
        blocks.append(SrtBlock(idx, s_ms, e_ms, text))
    return blocks, has_bom, bare_lf


def write_srt(path: Path, blocks: list[SrtBlock], newline: str = "\r\n") -> None:
    chunks = [
        f"{pos}\n{fmt_ms(b.start_ms)} --> {fmt_ms(b.end_ms)}\n{b.text.strip()}"
        for pos, b in enumerate(blocks, start=1)
    ]
    data = ("\n\n".join(chunks) + "\n").replace("\n", newline)
    path.write_text(data, encoding="utf-8", newline="")


def is_multi_speaker(text: str) -> bool:
    lines = text.split("\n")
    if len(lines) < 2:
        return False
    return sum(1 for ln in lines if re.match(r"^(?:<i>)?\s*-", ln.strip())) >= 2


def is_pure_music(text: str) -> bool:
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    return bool(lines) and all("♪" in ln for ln in lines)


def clean_blocks(blocks: list[SrtBlock]) -> tuple[list[SrtBlock], int, int, int]:
    """Xóa block nhạc thuần, credit phụ đề và tách dòng nhạc khỏi block hỗn hợp."""
    out: list[SrtBlock] = []
    rm_music = 0
    rm_credits = 0
    stripped_mixed = 0

    for b in blocks:
        if CREDIT_RE.search(strip_tags(b.text)):
            rm_credits += 1
            continue
        if is_pure_music(b.text):
            rm_music += 1
            continue
        lines = b.text.split("\n")
        if any("♪" in ln for ln in lines):
            kept = [ln for ln in lines if "♪" not in ln and ln.strip()]
            if len(kept) == 1 and re.match(r"^(?:<i>)?\s*-\s+", kept[0].strip()):
                kept[0] = re.sub(r"^((?:<i>)?\s*)-\s+", r"\1", kept[0].strip())
            text = "\n".join(kept).strip()
            if not text:
                rm_music += 1
                continue
            stripped_mixed += 1
            out.append(SrtBlock(b.index, b.start_ms, b.end_ms, text))
        else:
            out.append(SrtBlock(b.index, b.start_ms, b.end_ms, b.text))

    return out, rm_music, rm_credits, stripped_mixed


def balance_italics_single(text: str) -> tuple[bool, str]:
    stripped = text.strip()
    is_italic = stripped.startswith("<i>") and stripped.endswith("</i>") and stripped.count("<i>") == 1
    if is_italic:
        return True, stripped[3:-4].strip()
    return False, stripped


def load_protected_phrases(
    spec_path: Path | None = None,
    terms_path: Path | None = None,
) -> tuple[str, ...]:
    """Nạp danh sách cụm từ bảo vệ ngắt dòng từ file --terms hoặc file đặc tả --spec."""
    found: list[str] = []
    seen: set[str] = set()

    def add_term(raw: str) -> None:
        term = re.sub(r"\s+", " ", raw.strip().strip("\"'“”"))
        if " " not in term or not (3 <= len(term) <= 45):
            return
        if any(ch in term for ch in ("→", "|", "(", ")", "`")):
            return
        key = term.lower()
        if key not in seen:
            seen.add(key)
            found.append(term)

    if terms_path is not None:
        p = terms_path.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file --terms: {p}")
        content = p.read_text(encoding="utf-8-sig").strip()
        if content.startswith("["):
            items = json.loads(content)
            for item in items:
                if isinstance(item, str):
                    add_term(item)
        else:
            for line in content.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    add_term(line)

    if spec_path is not None:
        p = spec_path.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file --spec: {p}")
        text = p.read_text(encoding="utf-8-sig")
        fenced = FENCED_TERMS_RE.findall(text)
        if fenced:
            for block in fenced:
                for line in block.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        add_term(line)
        else:
            in_section = False
            for line in text.splitlines():
                heading = re.match(r"^#{1,6}\s+(.*)$", line)
                if heading:
                    in_section = bool(SPEC_TERM_SECTION_RE.search(heading.group(1)))
                    continue
                if not in_section:
                    continue
                if "→" in line:
                    rhs = line.split("→", 1)[1]
                    for part in rhs.split("/"):
                        for span in re.findall(r"`([^`]+)`", part):
                            add_term(span)
                else:
                    for span in re.findall(r"`([^`]+)`", line):
                        add_term(span)

    return tuple(found)


def wrap_single_text(
    text: str,
    max_line: int = 42,
    protected_phrases: tuple[str, ...] | list[str] = PROTECTED_PHRASES,
) -> str:
    if is_multi_speaker(text):
        return "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n"))

    is_italic, inner = balance_italics_single(text)
    if "<i>" in inner or "</i>" in inner:
        # Không phá thẻ italic nội dòng phức tạp
        return text

    flat = re.sub(r"\s*\n\s*", " ", inner).strip()
    if len(flat) <= max_line:
        return f"<i>{flat}</i>" if is_italic else flat

    mid = len(flat) / 2.0
    best: tuple[float, str] | None = None
    for m in re.finditer(r" ", flat):
        pos = m.start()
        left, right = flat[:pos], flat[pos + 1:]
        if not left or not right:
            continue
        score = abs(pos - mid)
        prev_ch = left[-1]
        next_word = right.split(" ", 1)[0].lower().strip('",.;:!?"')
        if prev_ch in ",;:":
            score -= 10
        elif prev_ch in ".?!":
            score -= 12
        elif next_word in BREAK_WORDS:
            score -= 5
        for phrase in protected_phrases:
            for pm in re.finditer(re.escape(phrase), flat, re.I):
                if pm.start() < pos < pm.end():
                    score += 35
                    break
        over = max(0, len(left) - max_line) + max(0, len(right) - max_line)
        score += over * 25
        if best is None or score < best[0]:
            best = (score, f"{left}\n{right}")

    wrapped = best[1] if best else flat
    return f"<i>{wrapped}</i>" if is_italic else wrapped


def has_sentence_boundary(text: str) -> bool:
    """Kiểm tra có ranh giới câu thật hay không (bỏ qua viết tắt như St., Dr., Mr., U.S.)."""
    for m in TERMINAL_RE.finditer(text):
        ch = m.group(0)[0]
        if ch == ".":
            prefix = text[: m.start() + 1]
            if ABBREV_END_RE.search(prefix) or INITIAL_END_RE.search(prefix):
                continue
        return True
    return False


def is_unfinished(text: str) -> bool:
    clean = strip_tags(text).strip()
    if not clean:
        return False
    if clean.endswith(("...", "…", ",")):
        return True
    return not clean.endswith((".", "?", "!", '."', '?"', '!"', "”", "--", "–", "—"))


def find_dangling_pairs(blocks: list[SrtBlock]) -> list[tuple[SrtBlock, SrtBlock]]:
    hits: list[tuple[SrtBlock, SrtBlock]] = []
    for i in range(len(blocks) - 1):
        a, b = blocks[i], blocks[i + 1]
        if is_multi_speaker(a.text) or is_multi_speaker(b.text):
            continue
        pa = strip_tags(a.text).strip()
        pb = strip_tags(b.text).strip()
        if pa.startswith("-") or pb.startswith("-"):
            continue
        flat_b = re.sub(r"\s*\n\s*", " ", pb).strip()
        if is_unfinished(a.text) and has_sentence_boundary(flat_b):
            hits.append((a, b))
    return hits


def cmd_inspect(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1

    blocks, has_bom, bare_lf = read_srt(srt_path)
    music_pure = [b.index for b in blocks if is_pure_music(b.text)]
    music_mixed = [b.index for b in blocks if not is_pure_music(b.text) and "♪" in b.text]
    credits = [b.index for b in blocks if CREDIT_RE.search(strip_tags(b.text))]

    merge_cands = []
    for i in range(len(blocks) - 1):
        a, b = blocks[i], blocks[i + 1]
        gap = b.start_ms - a.end_ms
        dur = b.end_ms - a.start_ms
        if gap > args.max_gap or dur > args.max_dur:
            continue
        if ("<i>" in a.text) != ("<i>" in b.text):
            continue
        if a.text.lstrip().startswith("-") or b.text.lstrip().startswith("-"):
            continue
        if is_unfinished(a.text):
            fa = re.sub(r"\s*\n\s*", " ", strip_tags(a.text)).strip()
            fb = re.sub(r"\s*\n\s*", " ", strip_tags(b.text)).strip()
            if len(fa) + 1 + len(fb) <= args.max_line * 2 + 6:
                merge_cands.append((a.index, b.index, gap, dur, len(fa) + 1 + len(fb), fa, fb))

    dangling = find_dangling_pairs(blocks)
    over_line = [
        b.index for b in blocks
        if any(len(ln) > args.max_line for ln in strip_tags(b.text).split("\n"))
    ]
    short_wrapped = [
        b.index for b in blocks
        if "\n" in b.text and not is_multi_speaker(b.text)
        and len(re.sub(r"\s*\n\s*", " ", strip_tags(b.text)).strip()) <= args.max_line
    ]

    print(f"File: {srt_path}")
    print(f"Tổng số block: {len(blocks)} | BOM={has_bom} | bareLF={bare_lf}")
    print(f"Nhạc thuần (♪): {len(music_pure)} {music_pure[:20]}")
    print(f"Nhạc trộn thoại: {len(music_mixed)} {music_mixed[:20]}")
    print(f"Credit phụ đề: {len(credits)} {credits}")
    print(f"Dòng > {args.max_line} ký tự: {len(over_line)}")
    print(f"Câu ngắn <= {args.max_line} ký tự bị ngắt dòng: {len(short_wrapped)}")
    print(f"Cặp nghi ngờ ghép câu ({len(merge_cands)}):")
    for a, b, gap, dur, ln, fa, fb in merge_cands:
        print(f"  {a:04d}+{b:04d} gap={gap:3d}ms dur={dur:4d}ms len={ln:2d} :: {fa}  >>>  {fb}")
    if dangling:
        print(f"Cặp nghi ngờ lệch ranh giới câu ({len(dangling)}):")
        for a, b in dangling:
            print(f"  {a.index:04d} -> {b.index:04d} :: {a.text.replace(chr(10), ' / ')} || {b.text.replace(chr(10), ' / ')}")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1
    blocks, _, _ = read_srt(srt_path)
    cleaned, rm_music, rm_credits, stripped = clean_blocks(blocks)
    out_path = srt_path if args.in_place else (Path(args.out).resolve() if args.out else srt_path.with_name(srt_path.stem + ".clean.srt"))
    write_srt(out_path, cleaned)
    print(
        f"Đã lưu: {out_path}\n"
        f"Block: {len(blocks)} -> {len(cleaned)} "
        f"(xóa {rm_music} nhạc, {rm_credits} credit, lọc {stripped} dòng nhạc trộn, đánh số 1..{len(cleaned)})"
    )
    return 0


def cmd_wrap(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1
    try:
        protected = load_protected_phrases(
            Path(args.spec) if args.spec else None,
            Path(args.terms) if args.terms else None,
        )
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp cụm từ bảo vệ: {exc}", file=sys.stderr)
        return 1
    blocks, _, _ = read_srt(srt_path)
    unwrapped = 0
    rewrapped = 0
    out: list[SrtBlock] = []
    for b in blocks:
        new_text = wrap_single_text(b.text, max_line=args.max_line, protected_phrases=protected)
        if "\n" in b.text and "\n" not in new_text:
            unwrapped += 1
        elif new_text != b.text:
            rewrapped += 1
        out.append(SrtBlock(b.index, b.start_ms, b.end_ms, new_text))
    out_path = srt_path if args.in_place else (Path(args.out).resolve() if args.out else srt_path.with_name(srt_path.stem + ".wrap.srt"))
    write_srt(out_path, out)
    extra = f", {len(protected)} cụm từ bảo vệ" if protected else ""
    print(f"Đã lưu: {out_path} (gộp về 1 dòng: {unwrapped}, cân lại dòng: {rewrapped}{extra})")
    return 0


def cmd_batch_dump(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1
    if args.batch < 1:
        print("Lỗi: --batch phải >= 1.", file=sys.stderr)
        return 1

    all_blocks, _, _ = read_srt(srt_path)
    if args.include_non_dialogue:
        blocks = all_blocks
        skipped = 0
    else:
        blocks = [
            b for b in all_blocks
            if not CREDIT_RE.search(strip_tags(b.text)) and not is_pure_music(b.text)
        ]
        skipped = len(all_blocks) - len(blocks)

    if not blocks:
        print("Lỗi: Không có block thoại nào sau khi lọc.", file=sys.stderr)
        return 1

    dangling_starts = {a.index for a, _ in find_dangling_pairs(blocks)}
    merge_starts: set[int] = set()
    for i in range(len(blocks) - 1):
        a, b = blocks[i], blocks[i + 1]
        gap = b.start_ms - a.end_ms
        dur = b.end_ms - a.start_ms
        if gap > args.max_gap or dur > args.max_dur:
            continue
        if ("<i>" in a.text) != ("<i>" in b.text):
            continue
        if a.text.lstrip().startswith("-") or b.text.lstrip().startswith("-"):
            continue
        if is_unfinished(a.text):
            fa = re.sub(r"\s*\n\s*", " ", strip_tags(a.text)).strip()
            fb = re.sub(r"\s*\n\s*", " ", strip_tags(b.text)).strip()
            if len(fa) + 1 + len(fb) <= args.max_line * 2 + 6:
                merge_starts.add(a.index)

    batches = [blocks[i : i + args.batch] for i in range(0, len(blocks), args.batch)]

    def render_batch(batch_idx: int, group: list[SrtBlock]) -> str:
        header = (
            f"# Batch {batch_idx}/{len(batches)} "
            f"(blocks {group[0].index}-{group[-1].index}, {len(group)} items, "
            f"skipped {skipped} music/credit)"
        )
        lines = [header]
        prev_end: int | None = None
        for b in group:
            gap_str = "---" if prev_end is None else f"{b.start_ms - prev_end}ms"
            prev_end = b.end_ms
            compact_text = " / ".join(ln.strip() for ln in b.text.splitlines() if ln.strip())
            flags: list[str] = []
            if is_unfinished(b.text):
                flags.append("unfinished")
            if b.index in merge_starts:
                flags.append("merge_next")
            if b.index in dangling_starts:
                flags.append("dangling_next")
            if any(len(ln) > args.max_line for ln in strip_tags(b.text).splitlines()):
                flags.append(f"len>{args.max_line}")
            suffix = f" | FLAGS: {','.join(flags)}" if flags else ""
            lines.append(
                f"{b.index:04d} [{fmt_ms(b.start_ms)}-->{fmt_ms(b.end_ms)} gap={gap_str}] "
                f"{compact_text}{suffix}"
            )
        return "\n".join(lines) + "\n"

    if args.batch_num is not None:
        if not (1 <= args.batch_num <= len(batches)):
            print(f"Lỗi: --batch-num phải nằm trong 1..{len(batches)}.", file=sys.stderr)
            return 1
        print(render_batch(args.batch_num, batches[args.batch_num - 1]), end="")
        return 0

    if args.out_dir:
        out_dir = Path(args.out_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"Đã xuất {len(batches)} batch vào {out_dir} (bỏ qua {skipped} nhạc/credit):")
        for idx, group in enumerate(batches, start=1):
            out_file = out_dir / f"batch_{idx:02d}.txt"
            out_file.write_text(render_batch(idx, group), encoding="utf-8")
            print(f"  {out_file.name}: block {group[0].index:04d}-{group[-1].index:04d} ({len(group)} dòng)")
        return 0

    print(f"Tổng số: {len(blocks)} block thoại ({len(batches)} batch <= {args.batch}), bỏ qua {skipped} nhạc/credit.")
    for idx, group in enumerate(batches, start=1):
        print(f"  Batch {idx}: block {group[0].index:04d}-{group[-1].index:04d} ({len(group)} dòng)")
    return 0


def probe_subtitle_streams(mkv_path: Path) -> list[dict]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        print("Lỗi: Chưa tìm thấy `ffprobe` trong PATH (thường đi kèm với `ffmpeg`).", file=sys.stderr)
        sys.exit(1)
    cmd = [
        ffprobe_bin, "-v", "error", "-select_streams", "s",
        "-show_entries", "stream=index,codec_name:stream_tags=language,title:stream_disposition=hearing_impaired,forced,default",
        "-of", "json", str(mkv_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        print(f"Lỗi ffprobe: {res.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(res.stdout or "{}").get("streams", [])


def stream_label(s: dict) -> str:
    tags = s.get("tags") or {}
    disp = s.get("disposition") or {}
    flags = [k for k in ("default", "forced", "hearing_impaired") if disp.get(k) == 1]
    return (
        f"stream={s.get('index')} codec={s.get('codec_name')} "
        f"lang={tags.get('language', '?')} title={tags.get('title', '')!r} flags={flags}"
    )


def cmd_extract_srt(args: argparse.Namespace) -> int:
    mkv_path = Path(args.mkv).expanduser().resolve()
    if not mkv_path.is_file():
        print(f"Lỗi: Không tìm thấy file video: {mkv_path}", file=sys.stderr)
        return 1

    streams = probe_subtitle_streams(mkv_path)
    if not streams:
        print(f"Lỗi: File không có track phụ đề mux sẵn nào: {mkv_path}", file=sys.stderr)
        return 1

    if args.list:
        print(f"Các track phụ đề trong {mkv_path.name}:")
        for s in streams:
            print("  " + stream_label(s))
        return 0

    candidates: list[tuple[tuple[int, int, int], dict]] = []
    for s in streams:
        codec = str(s.get("codec_name", "")).lower()
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        lang = str(tags.get("language", "")).strip().lower()
        title = str(tags.get("title", "")).strip()

        if codec not in TEXT_SUB_CODECS:
            continue
        if lang not in ENG_LANGS:
            continue
        if disp.get("hearing_impaired") == 1 or disp.get("forced") == 1:
            continue
        if BAD_SUB_TITLE_RE.search(title):
            continue

        # Ưu tiên: subrip/srt -> default=1 -> stream index nhỏ nhất
        score = (
            0 if codec in ("subrip", "srt") else 1,
            0 if disp.get("default") == 1 else 1,
            int(s.get("index", 999)),
        )
        candidates.append((score, s))

    if not candidates:
        print(
            "Lỗi: Không tìm thấy track phụ đề tiếng Anh thường (non-SDH, không forced, dạng text). "
            "Tuyệt đối không tự lấy bản SDH!\nDanh sách track hiện có:",
            file=sys.stderr,
        )
        for s in streams:
            print("  " + stream_label(s), file=sys.stderr)
        return 1

    candidates.sort(key=lambda item: item[0])
    chosen = candidates[0][1]
    stream_idx = chosen["index"]
    codec = str(chosen.get("codec_name", "")).lower()
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH.", file=sys.stderr)
        return 1

    out_path = Path(args.out).expanduser().resolve() if args.out else mkv_path.with_name(mkv_path.stem + ".eng.srt")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sub_codec = "copy" if codec in ("subrip", "srt") else "srt"
    cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(mkv_path),
        "-map", f"0:{stream_idx}",
        "-c:s", sub_codec,
        str(out_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        print(f"Lỗi tách phụ đề: {res.stderr.strip() or 'không tạo được file đầu ra'}", file=sys.stderr)
        return 1

    blocks, _, _ = read_srt(out_path)
    print(f"Đã chọn: {stream_label(chosen)}")
    print(f"Đã xuất: {out_path} ({len(blocks)} block, {out_path.stat().st_size} B)")
    return 0


def detect_silences(
    ffmpeg_bin: str,
    mkv_path: Path,
    start_ms: int,
    end_ms: int,
    noise: int = -28,
    min_dur: float = 0.10,
) -> list[tuple[int, int, float]]:
    """Trả về danh sách (abs_start_ms, abs_end_ms, dur_s) trong cửa sổ thời gian."""
    cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner",
        "-ss", fmt_ms(start_ms).replace(",", "."),
        "-to", fmt_ms(end_ms).replace(",", "."),
        "-i", str(mkv_path),
        "-af", f"silencedetect=noise={noise}dB:d={min_dur}",
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", res.stderr)]
    ends = re.findall(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", res.stderr)
    hits: list[tuple[int, int, float]] = []
    for idx, (e_str, d_str) in enumerate(ends):
        s_rel = starts[idx] if idx < len(starts) else max(0.0, float(e_str) - float(d_str))
        abs_s = start_ms + int(round(s_rel * 1000))
        abs_e = start_ms + int(round(float(e_str) * 1000))
        hits.append((abs_s, abs_e, float(d_str)))
    return hits


def split_window_times(
    start_ms: int,
    end_ms: int,
    parts: list[str],
    gap_ms: int = 100,
    silences: list[tuple[int, int, float]] | None = None,
) -> list[tuple[int, int]]:
    """Chia cửa sổ [start_ms, end_ms] cho >= 2 câu theo khoảng lặng thật hoặc tỷ lệ ký tự."""
    n = len(parts)
    if n < 2:
        return [(start_ms, end_ms)]
    total = end_ms - start_ms
    if total <= n:
        raise ValueError(f"Khoảng thời gian quá ngắn ({total}ms) để chia thành {n} phần.")

    weights = [max(1, len(re.sub(r"\s+", " ", strip_tags(p)).strip())) for p in parts]
    weight_sum = sum(weights)
    safe_gap = min(max(0, gap_ms), max(0, (total - n * 50) // (n - 1)))
    min_seg = max(1, min(150, (total - safe_gap * (n - 1)) // n))

    mids: list[int] = []
    acc = 0
    for k in range(n - 1):
        acc += weights[k]
        target = start_ms + int(round(total * acc / weight_sum))
        lo = (mids[-1] if mids else start_ms) + min_seg + safe_gap
        hi = end_ms - (n - 1 - k) * (min_seg + safe_gap)
        if lo > hi:
            target = start_ms + int(round(total * (k + 1) / n))
        else:
            target = max(lo, min(hi, target))
            if silences:
                radius = max(600, int(total * 0.25))
                candidates = [
                    (abs(((s + e) // 2) - target), (s + e) // 2)
                    for s, e, _ in silences
                    if lo <= ((s + e) // 2) <= hi and abs(((s + e) // 2) - target) <= radius
                ]
                if candidates:
                    candidates.sort(key=lambda item: item[0])
                    target = candidates[0][1]
        mids.append(target)

    windows: list[tuple[int, int]] = []
    cur = start_ms
    left_gap = safe_gap // 2
    right_gap = safe_gap - left_gap
    for mid in mids:
        seg_end = mid - left_gap
        if seg_end <= cur:
            seg_end = cur + 1
        windows.append((cur, seg_end))
        cur = mid + right_gap
    windows.append((cur, max(cur + 1, end_ms)))
    return windows


def _parse_time_value(value: int | str) -> int:
    if isinstance(value, (int, float)):
        return int(round(value))
    return parse_ms(str(value))


def parse_silence_ranges(spec: str) -> list[tuple[str, int, int]]:
    """Parse --ranges từ file JSON hoặc chuỗi 'start-end;start-end'."""
    p = Path(spec).expanduser()
    items: list[tuple[str, int, int]] = []
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError("File --ranges phải là JSON list.")
        for idx, entry in enumerate(data, start=1):
            if isinstance(entry, dict):
                label = str(entry.get("id", f"R{idx}"))
                s_ms = _parse_time_value(entry["start"])
                e_ms = _parse_time_value(entry["end"])
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                label = f"R{idx}"
                s_ms = _parse_time_value(entry[0])
                e_ms = _parse_time_value(entry[1])
            else:
                raise ValueError(f"Mục --ranges không hợp lệ: {entry!r}")
            if e_ms <= s_ms:
                raise ValueError(f"Khoảng {label} có end <= start.")
            items.append((label, s_ms, e_ms))
        return items

    for idx, chunk in enumerate(re.split(r"\s*;\s*", spec.strip()), start=1):
        if not chunk:
            continue
        parts = re.split(r"\s*(?:-->|\.\.|-)\s*", chunk)
        if len(parts) != 2:
            raise ValueError(f"Định dạng --ranges không hợp lệ: {chunk!r} (dùng start-end;start-end)")
        s_ms = parse_ms(parts[0])
        e_ms = parse_ms(parts[1])
        if e_ms <= s_ms:
            raise ValueError(f"Khoảng R{idx} có end <= start: {chunk!r}")
        items.append((f"R{idx}", s_ms, e_ms))
    return items


def cmd_silences(args: argparse.Namespace) -> int:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH.", file=sys.stderr)
        return 1
    mkv_path = Path(args.mkv).expanduser().resolve()
    if not mkv_path.is_file():
        print(f"Lỗi: Không tìm thấy file video: {mkv_path}", file=sys.stderr)
        return 1

    if args.ranges:
        try:
            ranges = parse_silence_ranges(args.ranges)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"Lỗi --ranges: {exc}", file=sys.stderr)
            return 1
        if not ranges:
            print("Lỗi: --ranges không có khoảng thời gian nào.", file=sys.stderr)
            return 1
        workers = max(1, min(args.workers, len(ranges)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                (label, s_ms, e_ms, pool.submit(detect_silences, ffmpeg_bin, mkv_path, s_ms, e_ms, args.noise, args.min_dur))
                for label, s_ms, e_ms in ranges
            ]
            results = [(label, s_ms, e_ms, fut.result()) for label, s_ms, e_ms, fut in futs]

        if args.json:
            payload = [
                {
                    "id": label,
                    "start": fmt_ms(s_ms),
                    "end": fmt_ms(e_ms),
                    "silences": [
                        {"start": fmt_ms(a), "end": fmt_ms(b), "dur": round(d, 3)}
                        for a, b, d in hits
                    ],
                }
                for label, s_ms, e_ms, hits in results
            ]
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        for label, s_ms, e_ms, hits in results:
            print(f"[{label}] {fmt_ms(s_ms)} --> {fmt_ms(e_ms)}")
            if not hits:
                print("  (không phát hiện khoảng lặng)")
            else:
                for abs_s, abs_e, dur_s in hits:
                    print(f"  {fmt_ms(abs_s)} --> {fmt_ms(abs_e)}  (dur={dur_s:.3f}s)")
        return 0

    if not args.start_ts or not args.end_ts:
        print("Lỗi: Cần truyền <start_ts> <end_ts> hoặc --ranges.", file=sys.stderr)
        return 1
    base_ms = parse_ms(args.start_ts)
    end_ms = parse_ms(args.end_ts)
    if end_ms <= base_ms:
        print("Lỗi: end_ts phải lớn hơn start_ts.", file=sys.stderr)
        return 1

    hits = detect_silences(ffmpeg_bin, mkv_path, base_ms, end_ms, args.noise, args.min_dur)
    if args.json:
        print(json.dumps(
            [{"start": fmt_ms(a), "end": fmt_ms(b), "dur": round(d, 3)} for a, b, d in hits],
            ensure_ascii=False,
            indent=2,
        ))
        return 0
    if not hits:
        print("Không phát hiện khoảng lặng nào (thử nâng --noise lên -24 hoặc -22).")
        return 0
    for abs_s, abs_e, dur_s in hits:
        print(f"{fmt_ms(abs_s)} --> {fmt_ms(abs_e)}  (dur={dur_s:.3f}s)")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    eng_path = Path(args.eng_srt).expanduser().resolve()
    json_path = Path(args.translations_json).expanduser().resolve()
    out_path = Path(args.out_vi_srt).expanduser().resolve()
    if not eng_path.is_file() or not json_path.is_file():
        print("Lỗi: Không tìm thấy file đầu vào.", file=sys.stderr)
        return 1

    try:
        protected = load_protected_phrases(
            Path(args.spec) if args.spec else None,
            Path(args.terms) if args.terms else None,
        )
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp cụm từ bảo vệ: {exc}", file=sys.stderr)
        return 1

    mkv_path: Path | None = None
    ffmpeg_bin: str | None = None
    if args.mkv:
        mkv_path = Path(args.mkv).expanduser().resolve()
        if not mkv_path.is_file():
            print(f"Lỗi: Không tìm thấy file video --mkv: {mkv_path}", file=sys.stderr)
            return 1
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH (cần cho --mkv silencedetect).", file=sys.stderr)
            return 1

    eng_blocks, _, _ = read_srt(eng_path)
    eng_by_idx = {b.index: b for b in eng_blocks}
    raw_data = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        print("Lỗi: File JSON phải là object.", file=sys.stderr)
        return 1

    structured = (
        isinstance(raw_data.get("translations"), dict)
        or any(isinstance(raw_data.get(k), list) for k in ("merge", "split", "rebalance"))
    )
    if structured:
        mapping_raw = raw_data.get("translations") or {}
        merges = raw_data.get("merge") or []
        splits = raw_data.get("split") or []
        rebalances = raw_data.get("rebalance") or []
    else:
        mapping_raw = raw_data
        merges, splits, rebalances = [], [], []

    try:
        mapping = {int(k): v for k, v in mapping_raw.items()}
    except ValueError as exc:
        print(f"Lỗi: Khóa số block trong JSON không hợp lệ: {exc}", file=sys.stderr)
        return 1

    consumed: set[int] = set()
    ops_by_first: dict[int, tuple[str, dict]] = {}

    def register_op(kind: str, indices: list[int], spec_item: dict) -> str | None:
        for idx in indices:
            if idx not in eng_by_idx:
                return f"Thao tác {kind} tham chiếu block không tồn tại: {idx}"
            if idx in consumed:
                return f"Block {idx} bị dùng trùng ở nhiều thao tác merge/split/rebalance."
        first = min(indices)
        consumed.update(indices)
        ops_by_first[first] = (kind, spec_item)
        return None

    for item in merges:
        idxs = [int(x) for x in item.get("blocks", [])]
        if len(idxs) < 2 or not str(item.get("text", "")).strip():
            print(f"Lỗi: Thao tác merge không hợp lệ: {item}", file=sys.stderr)
            return 1
        err = register_op("merge", idxs, {**item, "blocks": sorted(idxs)})
        if err:
            print(f"Lỗi: {err}", file=sys.stderr)
            return 1

    for item in splits:
        if "block" not in item:
            print(f"Lỗi: Thao tác split thiếu 'block': {item}", file=sys.stderr)
            return 1
        idx = int(item["block"])
        parts = [str(p).strip() for p in item.get("parts", []) if str(p).strip()]
        if len(parts) < 2:
            print(f"Lỗi: Thao tác split phải có >= 2 phần tử 'parts': {item}", file=sys.stderr)
            return 1
        err = register_op("split", [idx], {**item, "block": idx, "parts": parts})
        if err:
            print(f"Lỗi: {err}", file=sys.stderr)
            return 1

    for item in rebalances:
        idxs = [int(x) for x in item.get("blocks", [])]
        parts = [str(p).strip() for p in item.get("parts", []) if str(p).strip()]
        if len(idxs) < 2 or len(parts) < 2:
            print(f"Lỗi: Thao tác rebalance không hợp lệ: {item}", file=sys.stderr)
            return 1
        err = register_op("rebalance", idxs, {**item, "blocks": sorted(idxs), "parts": parts})
        if err:
            print(f"Lỗi: {err}", file=sys.stderr)
            return 1

    def resolve_parts(start_ms: int, end_ms: int, item: dict) -> list[SrtBlock]:
        parts: list[str] = item["parts"]
        explicit_times = item.get("times")
        if explicit_times is not None:
            if len(explicit_times) != len(parts):
                raise ValueError(f"Số mốc 'times' ({len(explicit_times)}) không khớp số 'parts' ({len(parts)}).")
            windows = [(_parse_time_value(s), _parse_time_value(e)) for s, e in explicit_times]
            prev_e = -1
            for ws, we in windows:
                if ws >= we or ws < prev_e:
                    raise ValueError(f"Mốc 'times' không hợp lệ hoặc chồng lấn: {windows}")
                prev_e = we
        else:
            silences = None
            if ffmpeg_bin and mkv_path:
                silences = detect_silences(ffmpeg_bin, mkv_path, start_ms, end_ms, args.noise, args.min_dur)
            windows = split_window_times(
                start_ms, end_ms, parts, int(item.get("gap_ms", args.gap_ms)), silences
            )
        out_parts: list[SrtBlock] = []
        for (ws, we), ptext in zip(windows, parts):
            txt = wrap_single_text(ptext, max_line=args.max_line, protected_phrases=protected) if args.auto_wrap else ptext
            out_parts.append(SrtBlock(0, ws, we, txt))
        return out_parts

    out: list[SrtBlock] = []
    missing = []
    skipped = 0
    rm_m_en = 0
    rm_c_en = 0
    merged_n = 0
    split_n = 0
    rebal_n = 0

    try:
        for b in eng_blocks:
            if b.index in ops_by_first:
                kind, item = ops_by_first[b.index]
                if kind == "merge":
                    grp = [eng_by_idx[i] for i in item["blocks"]]
                    txt = str(item["text"]).strip()
                    if args.auto_wrap:
                        txt = wrap_single_text(txt, max_line=args.max_line, protected_phrases=protected)
                    out.append(SrtBlock(grp[0].index, grp[0].start_ms, grp[-1].end_ms, txt))
                    merged_n += 1
                elif kind == "split":
                    out.extend(resolve_parts(b.start_ms, b.end_ms, item))
                    split_n += 1
                else:
                    grp = [eng_by_idx[i] for i in item["blocks"]]
                    out.extend(resolve_parts(grp[0].start_ms, grp[-1].end_ms, item))
                    rebal_n += 1
                continue
            if b.index in consumed:
                continue

            if args.auto_clean:
                if CREDIT_RE.search(strip_tags(b.text)):
                    rm_c_en += 1
                    continue
                if is_pure_music(b.text):
                    rm_m_en += 1
                    continue
            if b.index not in mapping:
                missing.append(b.index)
                continue
            val = mapping[b.index]
            if val is None or not str(val).strip():
                skipped += 1
                continue
            text = str(val).strip()
            if args.auto_wrap:
                text = wrap_single_text(text, max_line=args.max_line, protected_phrases=protected)
            out.append(SrtBlock(b.index, b.start_ms, b.end_ms, text))
    except ValueError as exc:
        print(f"Lỗi chia timeline: {exc}", file=sys.stderr)
        return 1

    if missing:
        print(f"Lỗi: Thiếu bản dịch cho {len(missing)} block: {missing[:20]}", file=sys.stderr)
        return 1

    if args.auto_clean:
        out, rm_m, rm_c, st_m = clean_blocks(out)
        print(
            f"Đã lọc tự động: xóa {rm_m_en + rm_m} nhạc, {rm_c_en + rm_c} credit, "
            f"tách {st_m} dòng nhạc trộn."
        )

    if merged_n or split_n or rebal_n:
        print(f"Đã áp dụng thao tác: {merged_n} ghép, {split_n} tách, {rebal_n} tái cân bằng.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_srt(out_path, out)
    print(f"Đã xuất: {out_path} ({len(out)} block, bỏ qua {skipped} block rỗng/null, đánh số 1..{len(out)})")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    vi_path = Path(args.vi_srt).expanduser().resolve()
    if not vi_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {vi_path}", file=sys.stderr)
        return 1

    blocks, has_bom, bare_lf = read_srt(vi_path)
    if not blocks:
        print("Lỗi: File .srt rỗng hoặc không parse được.", file=sys.stderr)
        return 1

    errors: list[str] = []
    warnings: list[str] = []

    if bare_lf > 0:
        warnings.append(f"Có {bare_lf} dòng LF đơn (không phải CRLF).")
    if has_bom:
        warnings.append("File có UTF-8 BOM.")

    prev_end = -1
    over_line = []
    over_2lines = []
    short_wrapped = []
    unbal_i = []
    music_hits = []
    credit_hits = []
    lone_dash = []

    for exp, b in enumerate(blocks, start=1):
        if b.index != exp:
            errors.append(f"Sai số thứ tự ở vị trí {exp}: gặp {b.index}")
            break
        if b.start_ms >= b.end_ms:
            errors.append(f"Block {b.index}: start >= end ({fmt_ms(b.start_ms)} --> {fmt_ms(b.end_ms)})")
        if b.start_ms < prev_end:
            errors.append(f"Block {b.index}: chồng lấn timestamp với block trước ({fmt_ms(b.start_ms)} < {fmt_ms(prev_end)})")
        prev_end = b.end_ms

        if b.text.count("<i>") != b.text.count("</i>"):
            unbal_i.append(b.index)
        if "♪" in b.text:
            music_hits.append(b.index)
        if CREDIT_RE.search(strip_tags(b.text)):
            credit_hits.append(b.index)

        lines = b.text.split("\n")
        plain_lines = [strip_tags(ln) for ln in lines]
        if len(lines) > 2:
            over_2lines.append(b.index)
        if any(len(ln) > args.max_line for ln in plain_lines):
            over_line.append((b.index, [len(ln) for ln in plain_lines]))
        if (
            len(plain_lines) >= 2
            and not is_multi_speaker(b.text)
            and len(re.sub(r"\s*\n\s*", " ", " ".join(plain_lines)).strip()) <= args.max_line
        ):
            short_wrapped.append((b.index, b.text.replace("\n", " / ")))
        if len(lines) == 1 and re.match(r"^(?:<i>)?\s*-\s+", b.text.strip()):
            lone_dash.append(b.index)

    dangling = find_dangling_pairs(blocks)

    if unbal_i:
        errors.append(f"Lệch thẻ <i>/</i>: {unbal_i[:15]}")
    if music_hits:
        errors.append(f"Còn sót ký hiệu ♪: {music_hits[:15]}")
    if credit_hits:
        errors.append(f"Còn sót credit phụ đề: {credit_hits[:15]}")
    if over_2lines:
        errors.append(f"Block > 2 dòng: {over_2lines[:15]}")
    if over_line:
        errors.append(f"Dòng > {args.max_line} ký tự ({len(over_line)}): {over_line[:15]}")
    if short_wrapped:
        warnings.append(f"Câu ngắn <= {args.max_line} ký tự bị ngắt dòng ({len(short_wrapped)}): {short_wrapped[:10]}")
    if lone_dash:
        warnings.append(f"Block 1 dòng còn dấu '- ' đầu câu: {lone_dash[:10]}")
    if dangling:
        warnings.append(
            f"Nghi ngờ lệch ranh giới câu ({len(dangling)}): "
            + "; ".join(f"{a.index}->{b.index}" for a, b in dangling[:10])
        )

    if args.orig:
        orig_blocks, _, _ = read_srt(Path(args.orig).expanduser().resolve())
        orig_clean, _, _, _ = clean_blocks(orig_blocks)
        if orig_clean:
            if blocks[0].start_ms != orig_clean[0].start_ms:
                warnings.append(
                    f"Mốc đầu khác file gốc sau lọc: VI={fmt_ms(blocks[0].start_ms)} vs EN={fmt_ms(orig_clean[0].start_ms)}"
                )
            if blocks[-1].end_ms != orig_clean[-1].end_ms:
                warnings.append(
                    f"Mốc cuối khác file gốc sau lọc: VI={fmt_ms(blocks[-1].end_ms)} vs EN={fmt_ms(orig_clean[-1].end_ms)}"
                )

    print(f"Audit: {vi_path.name} | {len(blocks)} block | 1..{len(blocks)} | size={vi_path.stat().st_size} B")
    for w in warnings:
        print(f"  [WARN] {w}")
    for e in errors:
        print(f"  [FAIL] {e}")
    if not errors:
        print("  [PASS] Đạt toàn bộ kiểm tra bắt buộc.")
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Công cụ xử lý và kiểm tra phụ đề .srt cho skill mkv-srt-vi.")
    sub = p.add_subparsers(dest="command", required=True)

    pi = sub.add_parser("inspect", help="Quét nhạc/credit, cặp câu cắt vụn, lệch ranh giới và dòng dài.")
    pi.add_argument("srt")
    pi.add_argument("--max-line", type=int, default=42)
    pi.add_argument("--max-gap", type=int, default=600)
    pi.add_argument("--max-dur", type=int, default=7000)
    pi.set_defaults(func=cmd_inspect)

    pc = sub.add_parser("clean", help="Xóa block nhạc/credit, lọc dòng nhạc trộn và đánh số 1..N.")
    pc.add_argument("srt")
    pc.add_argument("--in-place", action="store_true")
    pc.add_argument("--out")
    pc.set_defaults(func=cmd_clean)

    pbd = sub.add_parser("batch-dump", help="Xuất phụ đề gọn theo batch <= 100 block kèm cờ nghi ngờ để dịch.")
    pbd.add_argument("srt")
    pbd.add_argument("--batch", type=int, default=100, help="Số block thoại tối đa mỗi batch (mặc định: 100)")
    pbd.add_argument("--out-dir", help="Thư mục lưu batch_01.txt, batch_02.txt...")
    pbd.add_argument("--batch-num", type=int, help="In trực tiếp 1 batch (bắt đầu từ 1) ra stdout")
    pbd.add_argument("--max-line", type=int, default=42)
    pbd.add_argument("--max-gap", type=int, default=600)
    pbd.add_argument("--max-dur", type=int, default=7000)
    pbd.add_argument("--include-non-dialogue", action="store_true", help="Giữ cả block nhạc thuần/credit")
    pbd.set_defaults(func=cmd_batch_dump)

    pw = sub.add_parser("wrap", help="Gộp câu ngắn về 1 dòng và cân lại dòng > max-line (mặc định 42).")
    pw.add_argument("srt")
    pw.add_argument("--max-line", type=int, default=42)
    pw.add_argument("--spec", help="File đặc tả specs/<phim>.spec.md để nạp cụm từ bảo vệ ngắt dòng")
    pw.add_argument("--terms", help="File text/JSON liệt kê cụm từ bảo vệ ngắt dòng")
    pw.add_argument("--in-place", action="store_true")
    pw.add_argument("--out")
    pw.set_defaults(func=cmd_wrap)

    px = sub.add_parser("extract-srt", help="Tách track phụ đề tiếng Anh thường (tuyệt đối không lấy SDH/forced).")
    px.add_argument("mkv")
    px.add_argument("--out", help="Đường dẫn file .srt đầu ra (mặc định: <tên_mkv>.eng.srt)")
    px.add_argument("--list", action="store_true", help="Chỉ liệt kê các track phụ đề trong file .mkv")
    px.set_defaults(func=cmd_extract_srt)

    default_workers = max(1, min(4, os.cpu_count() or 2))
    ps = sub.add_parser("silences", help="Dò khoảng lặng âm thanh thật trong .mkv để cắt/tái cân bằng timeline.")
    ps.add_argument("mkv")
    ps.add_argument("start_ts", nargs="?", help="VD: 00:42:00,500")
    ps.add_argument("end_ts", nargs="?", help="VD: 00:42:05,500")
    ps.add_argument("--ranges", help="Chuỗi 'start-end;start-end' hoặc file JSON list để dò hàng loạt 1 lệnh")
    ps.add_argument("--workers", type=int, default=default_workers, help=f"Số ffmpeg song song với --ranges (mặc định: {default_workers})")
    ps.add_argument("--json", action="store_true", help="Xuất kết quả dạng JSON")
    ps.add_argument("--noise", type=int, default=-28, help="Ngưỡng dB (mặc định: -28)")
    ps.add_argument("--min-dur", type=float, default=0.10, help="Độ dài tối thiểu giây (mặc định: 0.10)")
    ps.set_defaults(func=cmd_silences)

    pb = sub.add_parser("build", help="Ghép file JSON bản dịch (hỗ trợ cả merge/split/rebalance) vào đúng timestamp gốc.")
    pb.add_argument("eng_srt")
    pb.add_argument("translations_json")
    pb.add_argument("out_vi_srt")
    pb.add_argument("--auto-clean", action="store_true")
    pb.add_argument("--auto-wrap", action="store_true")
    pb.add_argument("--max-line", type=int, default=42)
    pb.add_argument("--mkv", help="File .mkv để tự dò khoảng lặng silencedetect khi split/rebalance")
    pb.add_argument("--spec", help="File đặc tả specs/<phim>.spec.md để nạp cụm từ bảo vệ ngắt dòng")
    pb.add_argument("--terms", help="File text/JSON liệt kê cụm từ bảo vệ ngắt dòng")
    pb.add_argument("--gap-ms", type=int, default=100, help="Khe hở mặc định (ms) khi split/rebalance (mặc định: 100)")
    pb.add_argument("--noise", type=int, default=-28, help="Ngưỡng dB cho silencedetect khi truyền --mkv")
    pb.add_argument("--min-dur", type=float, default=0.10, help="Độ dài tối thiểu khoảng lặng (giây)")
    pb.set_defaults(func=cmd_build)

    pa = sub.add_parser("audit", help="Kiểm tra bắt buộc file .vi.srt đầu ra.")
    pa.add_argument("vi_srt")
    pa.add_argument("--max-line", type=int, default=42)
    pa.add_argument("--orig", help="File .srt gốc để đối chiếu mốc đầu/cuối")
    pa.set_defaults(func=cmd_audit)

    return p


def main() -> int:
    configure_utf8_console()
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
