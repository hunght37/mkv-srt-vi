#!/usr/bin/env python3
"""Bộ công cụ xử lý & kiểm tra phụ đề .srt cho skill mkv-srt-vi (chỉ dùng thư viện chuẩn + ffmpeg)."""

from __future__ import annotations

import argparse
import array
import bisect
import json
import math
import os
import re
import shutil
import statistics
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
PRONOUN_MATRIX_RE = re.compile(r"```pronoun-matrix\s*\n(.*?)```", re.S | re.I)
PRONOUN_RISK_TITLE_RE = re.compile(
    r"\b(?:mr|mrs|ms|dr|prof|sir|ma['’]am|boss|dad|mom|mommy|mother|father|son|daughter|honey|babe|partner|chief|captain|detective|judge|your\s+honor|officer|sarge|agent|director|senator|general)\b\.?",
    re.I,
)
THIRD_PERSON_AFTER_RE = r"(?!\s+(?:ấy|ta|đó|kia|này|trai|gái|họ|chồng|vợ|ruột|rể|dâu)\b)"
DIRECT_PRONOUN_WORDS = (
    "tôi", "tao", "mày", "tớ", "cậu", "anh", "em", "chị",
    "cô", "chú", "bác", "ông", "bà", "cháu", "ngài",
)
PRONOUN_BEFORE_SKIP = (
    r"(?<!chúng )(?<!tụi )(?<!bọn )(?<!mấy )(?<!các )(?<!những )(?<!hai )(?<!ba )"
    r"(?<!một )(?<!đàn )(?<!người )(?<!đứa )(?<!thằng )(?<!con )(?<!quý )(?<!mẹ )"
    r"(?<!bố )(?<!tình )(?<!đồng )(?<!nhà )(?<!phụ )(?<!quốc )(?<!chính )(?<!thủ )"
    r"(?<!công )(?<!mỹ )(?<!nữ )(?<!nam )(?<!bà )(?<!ông )(?<!anh )(?<!chị )"
    r"(?<!tiếng )(?<!nước )(?<!gốc )"
)
PRONOUN_AFTER_SKIP = (
    r"(?!\s+(?:ấy|ta|đó|kia|này|nọ|trai|gái|bé|nhỏ|già|trẻ|họ|chồng|vợ|ruột|"
    r"rể|dâu|chủ|lớn|cả|hàng|em|bạn|hùng|nội|ngoại|giáo|sĩ|bác|trưởng|phó|tộc|"
    r"cô|bầu|đồ|thơ|chí|mình|lập|lạ|nào|ý|tâm|thích|giải|trọng|đích|con|đơn|độc|"
    r"tiên|tổ|đặc|đọng|quạnh|trời|cha|nàng|chàng)\b)"
)
QUOTED_SPAN_RE = re.compile(r'["“][^"”]*["”]')
RESERVED_SPEAKER_IDS = frozenset({"UNKNOWN", "EXT", "CROWD", "VOICE", "BOTH", "ALL", "OFFSCREEN", "NARRATOR"})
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
BREAK_WORDS = frozenset({
    "nhưng", "mà", "nên", "vì", "để", "khi", "và", "hoặc", "rằng", "nếu",
    "của", "tại", "trong", "với", "về", "cho", "từ", "lúc", "trước", "sau",
    "thì", "đã", "sẽ", "mới", "vẫn", "chứ", "tuy", "rồi", "đến", "hỏi",
})
DANGLING_START_WORDS = frozenset({
    "của", "với", "cho", "trong", "tại", "từ", "về", "trên", "dưới", "giữa",
    "theo", "bằng", "ông", "bà", "anh", "chị", "em", "cô", "chú", "bác",
    "dì", "thầy", "đã", "đang", "sẽ", "vừa", "mới", "không", "chưa", "chẳng",
    "đừng", "hãy", "cũng", "vẫn", "rất", "quá", "hơn", "nhất", "bị", "được",
    "một", "những", "các", "mọi", "mỗi", "từng", "cái", "con", "người", "tôi",
    "chúng",
})
VI_COMPOUNDS = (
    "ngoại giao", "xã giao", "tình báo", "nội gián", "đặc vụ", "sĩ quan",
    "pháp lý", "luật sư", "biện lý", "thẩm phán", "tòa án", "phiên tòa",
    "bệnh viện", "bác sĩ", "y tá", "điều dưỡng", "cấp cứu", "phẫu thuật",
    "chẩn đoán", "xét nghiệm", "huyết áp", "bệnh nhân", "đột quỵ", "ung thư",
    "nhiễm trùng", "động mạch", "tĩnh mạch", "trái tim", "não bộ", "xương sườn",
    "tuyển mộ", "chiến dịch", "mật mã", "an ninh", "bí mật", "nhiệm vụ",
    "thẩm vấn", "truy lùng", "đánh bom", "khủng bố", "cộng sự", "thủ tiêu",
    "tài trợ", "hợp đồng", "thỏa thuận", "bằng chứng", "nhân chứng", "bảo mật",
    "tự do", "nguy hiểm", "cẩn thận", "bình tĩnh", "nghiêm trọng", "bất thường",
    "trách nhiệm", "đồng ý", "xin lỗi", "cảm ơn", "chúc mừng", "tạm biệt",
    "tuyệt đối", "thật lòng", "rõ ràng", "dễ dàng", "khẩn cấp", "tai nạn",
    "lao động", "giải mã", "liên lạc", "đồng nghiệp", "cấp trên", "gia đình",
    "chồng cũ", "vợ cũ", "bạn gái", "bạn trai", "hôn thê", "địa chỉ",
    "điện thoại", "thông tin", "dữ liệu", "hệ thống", "kế hoạch", "quy trình",
    "vị trí", "sân thượng", "nhà thuyền", "bến xe", "bộ đàm", "quần áo",
    "thiệp mời", "thực tập", "nhân viên", "phân tích", "lãnh đạo", "chính phủ",
    "nhà nước", "quốc gia", "thế giới", "thành phố", "cảnh sát", "quân đội",
    "thương tích", "phản quốc", "ám sát", "cơ quan", "trụ sở", "văn phòng",
    "căn hộ", "ngân hàng", "công ty", "cổ phần", "tỷ phú", "hồ sơ",
    "giấy tờ", "chìa khóa", "tài khoản", "kết quả", "vấn đề", "giải pháp",
    "tình hình", "cơ hội", "mục tiêu", "đe dọa", "hậu quả", "nguyên nhân",
    "lý do", "ý nghĩa", "suy nghĩ", "cảm xúc", "quyết định", "thời gian",
    "tương lai", "quá khứ", "hiện tại", "bồi thường", "bộ phận", "chuyên viên",
    "trưởng trạm", "phó trưởng", "phòng khám", "dân thường", "hoạt động",
    "thứ hai", "thứ ba", "cuối năm", "nửa kia", "phòng không", "quyến rũ",
    "nhà cung cấp", "tai mắt", "đại diện", "quyền truy cập", "đường dây",
    "vũ khí", "đảo chính", "tiểu đoàn", "sát thủ", "gián điệp", "lộ trình",
)
GLOSSARY_FENCED_RE = re.compile(r"```glossary\s*\n(.*?)```", re.S | re.I)
CALQUE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bđó là lý do tại sao\b", "Văn dịch máy: dùng 'vì vậy' / 'nên mới'"),
    (r"\bhãy chắc chắn rằng\b", "Văn dịch máy: dùng 'nhớ' / 'đảm bảo'"),
    (r"\btôi có thể giúp gì cho (?:bạn|anh|cô)\b", "Dịch cứng: dùng 'cần gì ạ?' / 'tôi giúp được gì?'"),
    (r"\bbạn có biết ý tôi là gì\b", "Dịch cứng: dùng 'hiểu ý tôi chứ?'"),
    (r"\bmột cách rất\b", "Dịch cứng trạng từ '-ly': diễn đạt thẳng động từ/tính từ"),
    (r"\bsự thật là rằng\b", "Dịch cứng: dùng 'sự thật là'"),
    (r"\bở cuối ngày\b", "Dịch cứng 'at the end of the day': dùng 'suy cho cùng' / 'cuối cùng'"),
)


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


def is_non_dialogue_block(text: str) -> bool:
    """True nếu block rỗng, chỉ chứa nhạc thuần (♪) hoặc credit phụ đề."""
    plain = strip_tags(text).strip()
    return not plain or bool(CREDIT_RE.search(plain)) or is_pure_music(text)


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


def load_extra_compounds(path: Path | None) -> tuple[str, ...]:
    if path is None:
        return ()
    p = path.expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy file --compound-dict: {p}")
    raw = p.read_text(encoding="utf-8-sig").strip()
    if raw.startswith("["):
        return tuple(str(x).strip() for x in json.loads(raw) if isinstance(x, str) and " " in x.strip())
    return tuple(ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.startswith("#") and " " in ln.strip())


def knuth_plass_break_2lines(
    flat: str,
    max_line: int = 42,
    protected_phrases: tuple[str, ...] | list[str] = PROTECTED_PHRASES,
    extra_compounds: tuple[str, ...] | list[str] = (),
) -> str:
    """Chọn điểm ngắt 2 dòng tối ưu theo mô hình Knuth–Plass (DP/chi phí toàn cục).

    Tối thiểu hóa: cân bằng + phạt top-heavy + thưởng dấu câu/liên từ
    + phạt cắt gãy từ ghép tiếng Việt/thuật ngữ spec + phạt rớt hư từ + phạt vượt CPL.
    """
    flat = re.sub(r"\s+", " ", flat).strip()
    words = flat.split(" ")
    if len(words) < 2:
        return flat

    # Dựng mảng vị trí ký tự [start, end) của từng từ & tập khoảng bị bảo vệ không được cắt giữa
    starts: list[int] = []
    pos = 0
    for w in words:
        starts.append(pos)
        pos += len(w) + 1

    # Lọc nhanh bằng substring (C-level) trước khi chạy regex để tăng tốc đáng kể trên cả tập phim
    flat_low = flat.lower()
    protected_spans: list[tuple[int, int, float]] = []
    for phrase in protected_phrases:
        if phrase.lower() not in flat_low:
            continue
        for pm in re.finditer(re.escape(phrase), flat, re.I):
            protected_spans.append((pm.start(), pm.end(), 45.0))
    for comp in (*VI_COMPOUNDS, *extra_compounds):
        if comp.lower() not in flat_low:
            continue
        for cm in re.finditer(rf"(?<!\w){re.escape(comp)}(?!\w)", flat, re.I):
            protected_spans.append((cm.start(), cm.end(), 40.0))

    n = len(words)
    # Trạng thái DP tối thiểu hóa chi phí khi chia thành 2 dòng: dp[k] = cost(words[:k]) + cost(words[k:])
    best: tuple[float, str] | None = None
    for k in range(1, n):
        split_char = starts[k] - 1
        left = flat[:split_char]
        right = flat[split_char + 1:]
        ll, lr = len(left), len(right)

        # Chi phí cân bằng kiểu Knuth–Plass + ưu tiên nhẹ kim tự tháp ngược (bottom-heavy)
        cost = abs(ll - lr) + ((ll - lr) * 0.6 if ll > lr + 3 else 0.0)

        # Chi phí cú pháp tại biên k
        prev_ch = left[-1]
        last_left_word = words[k - 1].lower().strip('",.;:!?—–"\'()')
        next_right_word = words[k].lower().strip('",.;:!?—–"\'()')
        if prev_ch in ".?!":
            cost -= 18.0
        elif prev_ch in ",;:—–":
            cost -= 12.0
        elif next_right_word in BREAK_WORDS:
            cost -= 6.0
        if prev_ch not in ".?!,;:—–" and last_left_word in DANGLING_START_WORDS:
            cost += 22.0

        # Phạt cắt gãy cụm từ bảo vệ / từ ghép tiếng Việt
        max_pen = 0.0
        for ps, pe, pen in protected_spans:
            if ps < split_char < pe and pen > max_pen:
                max_pen = pen
        cost += max_pen

        # Phạt nặng vượt CPL max_line
        over = max(0, ll - max_line) + max(0, lr - max_line)
        cost += over * 200.0

        if best is None or cost < best[0]:
            best = (cost, f"{left}\n{right}")

    return best[1] if best else flat


def wrap_single_text(
    text: str,
    max_line: int = 42,
    protected_phrases: tuple[str, ...] | list[str] = PROTECTED_PHRASES,
    extra_compounds: tuple[str, ...] | list[str] = (),
) -> str:
    if is_multi_speaker(text):
        return "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n"))

    is_italic, inner = balance_italics_single(text)
    if "<i>" in inner or "</i>" in inner:
        # Không phá thẻ italic nội dòng phức tạp
        return text

    flat = re.sub(r"\s+", " ", inner).strip()
    if len(flat) <= max_line:
        return f"<i>{flat}</i>" if is_italic else flat

    wrapped = knuth_plass_break_2lines(
        flat,
        max_line=max_line,
        protected_phrases=protected_phrases,
        extra_compounds=extra_compounds,
    )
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
        extra_compounds = load_extra_compounds(
            Path(args.compound_dict) if getattr(args, "compound_dict", None) else None
        )
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp cụm từ bảo vệ: {exc}", file=sys.stderr)
        return 1
    blocks, _, _ = read_srt(srt_path)
    unwrapped = 0
    rewrapped = 0
    out: list[SrtBlock] = []
    for b in blocks:
        new_text = wrap_single_text(
            b.text,
            max_line=args.max_line,
            protected_phrases=protected,
            extra_compounds=extra_compounds,
        )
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


def has_vocative_cue(plain: str) -> bool:
    for pat in (VOCATIVE_LEAD_RE, VOCATIVE_TAIL_RE):
        for m in pat.finditer(plain):
            if m.group(1).lower() not in VOCATIVE_STOPWORDS:
                return True
    return False


def detect_pronoun_risks(text: str, prev_gap_ms: int | None = None) -> list[str]:
    """Gắn cờ các block dễ nhầm vai vế/người nói để ưu tiên kiểm tra ảnh trước khi dịch."""
    risks: list[str] = []
    plain = strip_tags(text).strip()
    if is_multi_speaker(text) or re.match(r"^(?:both|all)\s*:", plain, re.I):
        risks.append("multi_speaker")
    if PRONOUN_RISK_TITLE_RE.search(plain):
        risks.append("title_cue")
    if has_vocative_cue(plain):
        risks.append("vocative_cue")
    if "<i>" in text and (prev_gap_ms is None or prev_gap_ms >= 1200):
        risks.append("italic_offscreen")
    if (prev_gap_ms is not None and prev_gap_ms >= 2000) and re.search(r"\b(?:you|he|she|they|him|her)\b", plain, re.I):
        risks.append("pronoun_after_cut")
    return risks


def _norm_term_set(items: object) -> tuple[str, ...]:
    if not items:
        return ()
    if isinstance(items, str):
        items = [items]
    return tuple(sorted({str(x).strip().lower() for x in items if str(x).strip()}))


def _base_pronoun_tokens(items: object) -> set[str]:
    tokens: set[str] = set()
    if not items:
        return tokens
    if isinstance(items, str):
        items = [items]
    for raw in items:
        s = str(raw).strip().lower()
        if not s:
            continue
        tokens.add(s)
        parts = s.split()
        if parts and parts[0] in DIRECT_PRONOUN_WORDS:
            tokens.add(parts[0])
    return tokens


def _character_name_tokens(char_info: dict | None, char_id: str) -> set[str]:
    toks = {char_id.lower()}
    if not char_info:
        return toks
    for raw in [char_info.get("name", ""), *(char_info.get("aliases") or [])]:
        for tok in re.findall(r"[A-Za-zÀ-ỹ]+", str(raw)):
            if len(tok) >= 2:
                toks.add(tok.lower())
    return toks


def load_pronoun_matrix(
    show_spec: Path | None = None,
    season_spec: Path | None = None,
    ep_spec: Path | None = None,
) -> dict:
    """Nạp và hợp nhất khối ```pronoun-matrix theo thứ tự kế thừa show -> season -> episode.

    Mọi rule mặc định đều bị KHÓA CỨNG (locked=True): nếu lớp con, mode cảnh hoặc
    khoảng block đổi `self`/`addr` so với baseline của cặp `(from, to)` mà không ghi
    `change_reason` (hoặc `reason`/`event`), ghi nhận vào `unjustified_changes`.
    """
    characters: dict[str, dict] = {}
    rule_map: dict[tuple, dict] = {}
    ordered_rules: list[dict] = []

    for layer_name, spec_path in (("show", show_spec), ("season", season_spec), ("ep", ep_spec)):
        if spec_path is None:
            continue
        p = spec_path.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file spec ({layer_name}): {p}")
        text = p.read_text(encoding="utf-8-sig")
        for raw_block in PRONOUN_MATRIX_RE.findall(text):
            data = json.loads(raw_block)
            if not isinstance(data, dict):
                raise ValueError(f"Khối pronoun-matrix trong {p.name} phải là JSON object.")
            for cid, info in (data.get("characters") or {}).items():
                if isinstance(info, dict):
                    key = str(cid).strip().upper()
                    merged = {**characters.get(key, {}), **info}
                    characters[key] = merged
            for raw_rule in (data.get("rules") or []):
                if not isinstance(raw_rule, dict):
                    continue
                fr = str(raw_rule.get("from", "")).strip().upper()
                to = str(raw_rule.get("to", "")).strip().upper()
                if not fr or not to:
                    continue
                mode = str(raw_rule.get("mode", "default")).strip().lower() or "default"
                fb = raw_rule.get("from_block")
                tb = raw_rule.get("to_block")
                rk = (fr, to, mode, fb, tb)
                entry = {
                    **raw_rule,
                    "from": fr,
                    "to": to,
                    "mode": mode,
                    "layer": layer_name,
                    "locked": raw_rule.get("locked", True),
                    "rule_key": f"{fr}->{to}:{mode}:{fb if fb is not None else '*'}-{tb if tb is not None else '*'}:{layer_name}",
                }
                rule_map[rk] = entry
                ordered_rules.append(entry)

    # Kiểm tra khóa cứng: mọi thay đổi self/addr so với baseline của (from, to) phải có lý do
    baselines: dict[tuple[str, str], dict] = {}
    for r in ordered_rules:
        pair = (r["from"], r["to"])
        if pair not in baselines:
            baselines[pair] = r
        elif baselines[pair].get("mode") != "default" and r.get("mode") == "default" and r.get("from_block") is None:
            baselines[pair] = r

    unjustified_changes: list[str] = []
    for r in rule_map.values():
        pair = (r["from"], r["to"])
        base = baselines.get(pair)
        if not base or base is r or not r.get("locked", True):
            continue
        diff_self = _norm_term_set(r.get("self")) != _norm_term_set(base.get("self"))
        diff_addr = _norm_term_set(r.get("addr")) != _norm_term_set(base.get("addr"))
        if not (diff_self or diff_addr):
            continue
        reason = str(r.get("change_reason") or r.get("reason") or r.get("event") or "").strip()
        if not reason:
            scope = f"mode={r['mode']}"
            if r.get("from_block") is not None or r.get("to_block") is not None:
                scope += f", block={r.get('from_block', '*')}..{r.get('to_block', '*')}"
            unjustified_changes.append(
                f"Khóa xưng hô chưa có lý do biến cố: {r['from']}→{r['to']} [{r['layer']}, {scope}] "
                f"đổi từ self={base.get('self')}/addr={base.get('addr')} "
                f"sang self={r.get('self')}/addr={r.get('addr')} (thiếu change_reason)."
            )

    return {
        "characters": characters,
        "rules": list(rule_map.values()),
        "unjustified_changes": unjustified_changes,
    }


def resolve_pronoun_rule(
    matrix: dict,
    from_id: str,
    to_id: str,
    mode: str = "default",
    block_idx: int | None = None,
) -> dict | None:
    """Chọn rule khớp cụ thể nhất: (đúng block range + đúng mode) > mode > default."""
    fr = from_id.strip().upper()
    to = to_id.strip().upper()
    req_mode = (mode or "default").strip().lower()
    candidates: list[tuple[tuple[int, int, int, int], dict]] = []
    layer_rank = {"show": 0, "season": 1, "ep": 2}

    for r in matrix.get("rules") or []:
        if r.get("from") != fr or r.get("to") != to:
            continue
        rm = str(r.get("mode", "default")).lower()
        if rm not in (req_mode, "default"):
            continue
        fb = r.get("from_block")
        tb = r.get("to_block")
        if block_idx is not None:
            if fb is not None and block_idx < int(fb):
                continue
            if tb is not None and block_idx > int(tb):
                continue
        elif fb is not None or tb is not None:
            continue

        score = (
            1 if (fb is not None or tb is not None) else 0,
            1 if rm == req_mode else 0,
            layer_rank.get(r.get("layer", "show"), 0),
            -(int(tb) - int(fb)) if (fb is not None and tb is not None) else 0,
        )
        candidates.append((score, r))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def load_dialogue_map(path: Path) -> dict:
    p = path.expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy file dialogue_map: {p}")
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("dialogue_map.json phải là JSON object.")
    scenes_by_id: dict[str, dict] = {}
    for sc in (data.get("scenes") or []):
        if isinstance(sc, dict) and sc.get("id"):
            scenes_by_id[str(sc["id"])] = sc
    lines: dict[int, dict] = {}
    for k, v in (data.get("lines") or {}).items():
        if isinstance(v, dict):
            lines[int(k)] = v
    return {"scenes": list(scenes_by_id.values()), "scenes_by_id": scenes_by_id, "lines": lines}


def _match_pronoun_term(term: str, text: str) -> bool:
    cleaned = QUOTED_SPAN_RE.sub(" ", text)
    raw = term.strip()
    if not raw:
        return False
    escaped = re.escape(raw)
    if raw.lower() in DIRECT_PRONOUN_WORDS:
        pat = rf"{PRONOUN_BEFORE_SKIP}(?<!\w){escaped}(?!\w){PRONOUN_AFTER_SKIP}"
    else:
        pat = rf"(?<!\w){escaped}(?!\w){THIRD_PERSON_AFTER_RE}"
    return bool(re.search(pat, cleaned, re.I))


def _map_vi_block_to_orig_indices(
    vi_block: SrtBlock,
    orig_blocks: list[SrtBlock] | None,
) -> list[int]:
    if not orig_blocks:
        return [vi_block.index]
    exact = [ob.index for ob in orig_blocks if ob.start_ms == vi_block.start_ms]
    if exact:
        return exact
    overlapping = [
        ob.index for ob in orig_blocks
        if min(ob.end_ms, vi_block.end_ms) > max(ob.start_ms, vi_block.start_ms)
    ]
    return overlapping or [vi_block.index]


def _find_unexpected_pronouns(
    segment: str,
    allowed_tokens: set[str],
    listener_tokens: set[str],
) -> list[str]:
    """Tìm đại từ ngôi 1/2 trực tiếp nằm ngoài whitelist của rule đã khóa."""
    cleaned = QUOTED_SPAN_RE.sub(" ", segment)
    unexpected: list[str] = []
    seen: set[str] = set()
    for p in DIRECT_PRONOUN_WORDS:
        if p in allowed_tokens:
            continue
        pat = rf"{PRONOUN_BEFORE_SKIP}(?<!\w){re.escape(p)}(?!\w){PRONOUN_AFTER_SKIP}"
        for m in re.finditer(pat, cleaned, re.I):
            # Nếu đi kèm Tên Riêng viết hoa (VD: "ngài Harry", "bà Kerkering") không phải người nghe -> bỏ qua
            tail = cleaned[m.end():]
            cap_m = re.match(r"^\s+([A-ZÀ-Ỹ][a-zà-ỹ]+)", tail)
            if cap_m and cap_m.group(1).lower() not in listener_tokens:
                continue
            if p not in seen:
                seen.add(p)
                unexpected.append(p)
    return unexpected


def check_pronouns(
    vi_blocks: list[SrtBlock],
    dialogue_map: dict,
    matrix: dict,
    orig_blocks: list[SrtBlock] | None = None,
    stats: dict | None = None,
) -> tuple[list[str], list[str], int]:
    """Kiểm tra chặt nhận diện nhân vật & khóa xưng hô toàn tập.

    - Bắt cặp/từ đại từ bị cấm (`forbid`).
    - Bắt đổi xưng hô không có lý do biến cố (`change_reason`).
    - Bắt đại từ ngôi 1/2 nằm ngoài whitelist (`self`/`addr`/`allow_extra`).
    - Bắt lẫn hệ xưng hô cả trong cùng cảnh lẫn xuyên cảnh toàn tập.
    - Bắt nhân vật chưa khai báo, lệch danh sách `present` trong cảnh,
      độ phủ `dialogue_map` thiếu block, và block `confidence: low/pending`.
    """
    forbidden_hits: list[str] = []
    warnings: list[str] = []
    strict_issues: list[str] = []
    checked = 0
    mapped_blocks = 0
    unmapped_indices: list[int] = []
    missing_rule_pairs: set[str] = set()
    unknown_chars: list[str] = []
    cast_mismatches: list[str] = []
    low_conf_blocks: list[int] = []
    unexpected_hits: list[str] = []
    cross_scene_hits: list[str] = []

    characters: dict[str, dict] = matrix.get("characters") or {}
    scenes_by_id = dialogue_map.get("scenes_by_id") or {}
    lines_map: dict[int, dict] = dialogue_map.get("lines") or {}

    for umsg in (matrix.get("unjustified_changes") or []):
        warnings.append(umsg)
        strict_issues.append(umsg)

    scene_registers: dict[tuple[str, str, str, str], list[tuple[int, str, str]]] = {}
    episode_registers: dict[tuple[str, str, str, str], list[tuple[int, str, str]]] = {}

    for vb in vi_blocks:
        orig_idxs = _map_vi_block_to_orig_indices(vb, orig_blocks)
        entry = next((lines_map[i] for i in orig_idxs if i in lines_map), None)
        if not entry:
            unmapped_indices.append(vb.index)
            continue
        mapped_blocks += 1
        ref_idx = next((i for i in orig_idxs if i in lines_map), vb.index)
        scene_id = str(entry.get("scene") or "")
        scene = scenes_by_id.get(scene_id, {})
        mode = str(entry.get("mode") or scene.get("mode") or "default").lower()

        conf = str(entry.get("confidence") or "").strip().lower()
        if conf in ("low", "pending"):
            low_conf_blocks.append(vb.index)

        raw_lines = [strip_tags(ln).strip() for ln in vb.text.split("\n") if strip_tags(ln).strip()]
        has_reply = bool(entry.get("reply_from") and entry.get("reply_to"))

        # Kiểm tra độ tin cậy nhân vật & khớp `present` của cảnh
        present_raw = scene.get("present") or []
        present_set = {str(x).strip().upper() for x in present_raw if str(x).strip()}
        is_offscreen = bool(entry.get("offscreen") or str(entry.get("channel") or "").strip())
        is_guest = bool(entry.get("guest"))

        all_ids_in_entry: list[str] = []
        for k in ("from", "to", "reply_from", "reply_to"):
            v = entry.get(k)
            if v:
                all_ids_in_entry.append(str(v).strip().upper())

        if characters and not is_guest:
            for cid in all_ids_in_entry:
                if cid not in characters and cid not in RESERVED_SPEAKER_IDS:
                    msg = f"Block {vb.index} (gốc #{ref_idx}): nhân vật '{cid}' chưa khai báo trong pronoun-matrix."
                    unknown_chars.append(msg)
        if present_set and not is_offscreen:
            for cid in all_ids_in_entry:
                if cid not in present_set and cid not in RESERVED_SPEAKER_IDS:
                    msg = (
                        f"Block {vb.index} (gốc #{ref_idx}, cảnh {scene_id}): "
                        f"'{cid}' không nằm trong present={sorted(present_set)} "
                        f"(nếu gọi điện/ngoài hình hãy gắn \"offscreen\": true hoặc \"channel\")."
                    )
                    cast_mismatches.append(msg)

        turns: list[tuple[str, str, str]] = []
        if has_reply:
            if len(raw_lines) < 2:
                msg = (
                    f"Block {vb.index} (gốc #{ref_idx}): dialogue_map có 2 lượt nói "
                    f"nhưng phụ đề chỉ có {len(raw_lines)} dòng."
                )
                warnings.append(msg)
                strict_issues.append(msg)
                continue
            if entry.get("from") and entry.get("to"):
                turns.append((str(entry["from"]), str(entry["to"]), raw_lines[0]))
            turns.append((str(entry["reply_from"]), str(entry["reply_to"]), raw_lines[1]))
        elif entry.get("from") and entry.get("to"):
            turns.append((str(entry["from"]), str(entry["to"]), " ".join(raw_lines)))
        else:
            unmapped_indices.append(vb.index)
            continue

        for fr, to, segment in turns:
            fr_u, to_u = fr.strip().upper(), to.strip().upper()
            rule = resolve_pronoun_rule(matrix, fr_u, to_u, mode=mode, block_idx=ref_idx)
            if not rule:
                missing_rule_pairs.add(f"{fr_u}→{to_u} [{mode}]")
                continue
            checked += 1
            forbid_hit_here = False
            for pair in (rule.get("forbid") or []):
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    p_self, p_addr = str(pair[0]), str(pair[1])
                    if _match_pronoun_term(p_self, segment) and _match_pronoun_term(p_addr, segment):
                        forbidden_hits.append(
                            f"Block {vb.index} (gốc #{ref_idx}, {fr_u}→{to_u} [{mode}]): "
                            f"chứa cặp đại từ bị cấm ({p_self} – {p_addr}) :: {segment}"
                        )
                        forbid_hit_here = True
                elif isinstance(pair, str) and _match_pronoun_term(pair, segment):
                    forbidden_hits.append(
                        f"Block {vb.index} (gốc #{ref_idx}, {fr_u}→{to_u} [{mode}]): "
                        f"chứa đại từ bị cấm ({pair}) :: {segment}"
                    )
                    forbid_hit_here = True

            allowed_self = [str(x) for x in (rule.get("self") or [])]
            allowed_addr = [str(x) for x in (rule.get("addr") or [])]
            allow_extra = [str(x) for x in (rule.get("allow_extra") or [])]
            if not forbid_hit_here and (allowed_self or allowed_addr):
                allowed_tokens = _base_pronoun_tokens([*allowed_self, *allowed_addr, *allow_extra])
                listener_tokens = _character_name_tokens(characters.get(to_u), to_u)
                bad_extra = _find_unexpected_pronouns(segment, allowed_tokens, listener_tokens)
                if bad_extra:
                    unexpected_hits.append(
                        f"Block {vb.index} (gốc #{ref_idx}, {fr_u}→{to_u} [{mode}]): "
                        f"đại từ ngoài hệ đã khóa ({', '.join(bad_extra)}; khóa={allowed_self}/{allowed_addr}) :: {segment}"
                    )

            s_hits = [w for w in allowed_self if _match_pronoun_term(w, segment)]
            a_hits = [w for w in allowed_addr if _match_pronoun_term(w, segment)]
            if s_hits and a_hits:
                sig = f"{s_hits[0].lower()}/{a_hits[0].lower()}"
                reg_key = (scene_id or f"b{ref_idx}", fr_u, to_u, mode)
                scene_registers.setdefault(reg_key, []).append((vb.index, sig, segment))
                ep_key = (fr_u, to_u, mode, str(rule.get("rule_key") or "default"))
                episode_registers.setdefault(ep_key, []).append((vb.index, sig, segment))

    for (sc, fr, to, mode), obs in scene_registers.items():
        sigs = sorted({sig for _, sig, _ in obs})
        if len(sigs) >= 2:
            sample = "; ".join(f"#{idx}:{sig}" for idx, sig, _ in obs[:4])
            msg = f"Cảnh {sc} ({fr}→{to} [{mode}]): lẫn nhiều hệ xưng hô {sigs} ({sample})"
            warnings.append(msg)
            strict_issues.append(msg)

    reported_scene_pairs = {
        (fr, to, mode)
        for (sc, fr, to, mode), obs in scene_registers.items()
        if len({sig for _, sig, _ in obs}) >= 2
    }
    for (fr, to, mode, _rkey), obs in episode_registers.items():
        sigs = sorted({sig for _, sig, _ in obs})
        if len(sigs) >= 2 and (fr, to, mode) not in reported_scene_pairs:
            sample = "; ".join(f"#{idx}:{sig}" for idx, sig, _ in obs[:4])
            msg = f"Trôi xưng hô xuyên cảnh toàn tập ({fr}→{to} [{mode}]): xuất hiện cả {sigs} ({sample})"
            cross_scene_hits.append(msg)

    if unmapped_indices:
        msg = (
            f"Độ phủ dialogue_map chưa đủ 100%: {mapped_blocks}/{len(vi_blocks)} block "
            f"(thiếu {len(unmapped_indices)} block, VD: {unmapped_indices[:12]})"
        )
        warnings.append(msg)
        strict_issues.append(msg)
    if missing_rule_pairs:
        warnings.append(
            f"Cặp nhân vật chưa có rule khóa trong pronoun-matrix: {sorted(missing_rule_pairs)[:10]}"
        )
    if low_conf_blocks:
        msg = f"Có {len(low_conf_blocks)} block chưa xác nhận mặt người nói (confidence low/pending): {low_conf_blocks[:12]}"
        warnings.append(msg)
        strict_issues.append(msg)
    for msg in unknown_chars:
        warnings.append(msg)
        strict_issues.append(msg)
    for msg in cast_mismatches:
        warnings.append(msg)
        strict_issues.append(msg)
    for msg in unexpected_hits:
        warnings.append(msg)
        strict_issues.append(msg)
    for msg in cross_scene_hits:
        warnings.append(msg)
        strict_issues.append(msg)

    if stats is not None:
        stats.update({
            "total_blocks": len(vi_blocks),
            "mapped_blocks": mapped_blocks,
            "unmapped_count": len(unmapped_indices),
            "unknown_chars": len(unknown_chars),
            "cast_mismatches": len(cast_mismatches),
            "low_conf_count": len(low_conf_blocks),
            "unexpected_count": len(unexpected_hits),
            "cross_scene_count": len(cross_scene_hits),
            "strict_issues": strict_issues,
        })

    return forbidden_hits, warnings, checked


def cmd_init_dialogue_map(args: argparse.Namespace) -> int:
    """Khởi tạo khung dialogue_map.json đủ 100% block thoại kèm cảnh, risks & gợi ý tên."""
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file .srt: {srt_path}", file=sys.stderr)
        return 1

    try:
        matrix = (
            load_pronoun_matrix(
                Path(args.spec) if args.spec else None,
                Path(args.season_spec) if args.season_spec else None,
                Path(args.ep_spec) if args.ep_spec else None,
            )
            if (args.spec or args.season_spec or args.ep_spec)
            else {"characters": {}, "rules": [], "unjustified_changes": []}
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp pronoun-matrix: {exc}", file=sys.stderr)
        return 1

    all_blocks, _, _ = read_srt(srt_path)
    dialogue_blocks = [
        b for b in all_blocks
        if not CREDIT_RE.search(strip_tags(b.text)) and not is_pure_music(b.text)
    ]
    if not dialogue_blocks:
        print("Lỗi: Không có block thoại hợp lệ.", file=sys.stderr)
        return 1

    scenes: list[dict] = []
    if args.frames_map:
        fmp = Path(args.frames_map).expanduser().resolve()
        if not fmp.is_file():
            print(f"Lỗi: Không tìm thấy --frames-map: {fmp}", file=sys.stderr)
            return 1
        fm = json.loads(fmp.read_text(encoding="utf-8-sig"))
        for sc in (fm.get("scenes") or []):
            scenes.append({
                "id": sc["id"],
                "start_block": int(sc["start_block"]),
                "end_block": int(sc["end_block"]),
                "mode": "default",
                "present": [],
                "change_reason": "",
            })
    if not scenes:
        groups: list[list[SrtBlock]] = [[dialogue_blocks[0]]]
        for prev, cur in zip(dialogue_blocks, dialogue_blocks[1:]):
            if cur.start_ms - prev.end_ms >= args.scene_gap:
                groups.append([cur])
            else:
                groups[-1].append(cur)
        for i, grp in enumerate(groups, start=1):
            scenes.append({
                "id": f"S{i:02d}",
                "start_block": grp[0].index,
                "end_block": grp[-1].index,
                "mode": "default",
                "present": [],
                "change_reason": "",
            })

    def scene_for_block(idx: int) -> str:
        for sc in scenes:
            if sc["start_block"] <= idx <= sc["end_block"]:
                return sc["id"]
        return scenes[-1]["id"]

    # Xây tập token tên/bí danh để chỉ GỢI Ý `name_hits` (không tự khóa `from`/`to` khi chưa xem ảnh)
    char_aliases: list[tuple[str, list[str]]] = []
    for cid, info in (matrix.get("characters") or {}).items():
        toks = sorted(_character_name_tokens(info, cid), key=len, reverse=True)
        char_aliases.append((cid, [t for t in toks if len(t) >= 3]))

    lines_out: dict[str, dict] = {}
    prev_end: int | None = None
    for b in dialogue_blocks:
        gap_ms = None if prev_end is None else (b.start_ms - prev_end)
        prev_end = b.end_ms
        plain = re.sub(r"\s*\n\s*", " / ", strip_tags(b.text)).strip()
        risks = detect_pronoun_risks(b.text, gap_ms)
        name_hits = [
            cid for cid, toks in char_aliases
            if any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", plain, re.I) for t in toks)
        ]
        item: dict = {
            "scene": scene_for_block(b.index),
            "time": f"{fmt_ms(b.start_ms)} --> {fmt_ms(b.end_ms)}",
            "en": plain,
            "from": "",
            "to": "",
            "confidence": "pending",
            "evidence": "",
        }
        if is_multi_speaker(b.text):
            item["multi_speaker"] = True
            item["reply_from"] = ""
            item["reply_to"] = ""
        if risks:
            item["risks"] = risks
        if name_hits:
            item["name_hits"] = name_hits
        lines_out[str(b.index)] = item

    payload = {
        "source_srt": srt_path.name,
        "known_characters": {
            cid: {
                "name": info.get("name", ""),
                "gender": info.get("gender", ""),
                "age": info.get("age", ""),
                "appearance": info.get("appearance", ""),
                **({"disguises": info["disguises"]} if info.get("disguises") else {}),
                **({"aliases": info["aliases"]} if info.get("aliases") else {}),
            }
            for cid, info in (matrix.get("characters") or {}).items()
        },
        "scenes": scenes,
        "lines": lines_out,
    }
    out_p = Path(args.out).expanduser().resolve() if args.out else srt_path.with_suffix(".dialogue_map.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    n_risk = sum(1 for v in lines_out.values() if v.get("risks"))
    print(
        f"Đã tạo khung dialogue_map: {out_p} "
        f"({len(lines_out)} block thoại, {len(scenes)} cảnh, {n_risk} block rủi ro, "
        f"{len(payload['known_characters'])} nhân vật)."
    )
    return 0


def cmd_batch_dump(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1
    if args.batch < 1:
        print("Lỗi: --batch phải >= 1.", file=sys.stderr)
        return 1

    try:
        dmap = load_dialogue_map(Path(args.dialogue_map)) if args.dialogue_map else None
        matrix = (
            load_pronoun_matrix(
                Path(args.spec) if args.spec else None,
                Path(args.season_spec) if args.season_spec else None,
                Path(args.ep_spec) if args.ep_spec else None,
            )
            if (args.spec or args.season_spec or args.ep_spec)
            else None
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp dữ liệu xưng hô: {exc}", file=sys.stderr)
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

    # Chia batch (ưu tiên cắt tại ranh giới cảnh gap >= 1500ms trong 75%..100% cuối batch)
    batches: list[list[SrtBlock]] = []
    start_pos = 0
    while start_pos < len(blocks):
        end_pos = min(len(blocks), start_pos + args.batch)
        if end_pos < len(blocks) and args.prefer_scene_boundary and args.batch >= 8:
            lo = start_pos + max(1, int(args.batch * 0.75))
            best_split = end_pos
            best_gap = -1
            for cand in range(lo, end_pos + 1):
                if 0 < cand < len(blocks):
                    g = blocks[cand].start_ms - blocks[cand - 1].end_ms
                    if g >= 1500 and g > best_gap:
                        best_gap = g
                        best_split = cand
            end_pos = best_split
        batches.append(blocks[start_pos:end_pos])
        start_pos = end_pos

    scenes_by_id = dmap["scenes_by_id"] if dmap else {}
    lines_map = dmap["lines"] if dmap else {}

    def format_speaker_tag(b: SrtBlock) -> str:
        entry = lines_map.get(b.index)
        if not entry:
            return ""
        sc_id = str(entry.get("scene") or "")
        sc = scenes_by_id.get(sc_id, {})
        mode = str(entry.get("mode") or sc.get("mode") or "default").lower()
        fr = str(entry.get("from") or "?")
        to = str(entry.get("to") or "?")
        tag_parts = [f"{sc_id} {mode}".strip(), f"{fr}→{to}"]
        if matrix and fr != "?" and to != "?":
            rule = resolve_pronoun_rule(matrix, fr, to, mode=mode, block_idx=b.index)
            if rule:
                s = "/".join(str(x) for x in (rule.get("self") or []))
                a = "/".join(str(x) for x in (rule.get("addr") or []))
                if s or a:
                    tag_parts.append(f"xưng={s} gọi={a}")
        if entry.get("reply_from") and entry.get("reply_to"):
            rf_s, rt_s = str(entry["reply_from"]), str(entry["reply_to"])
            rep_part = f"đáp={rf_s}→{rt_s}"
            if matrix:
                rep_rule = resolve_pronoun_rule(matrix, rf_s, rt_s, mode=mode, block_idx=b.index)
                if rep_rule:
                    rs = "/".join(str(x) for x in (rep_rule.get("self") or []))
                    ra = "/".join(str(x) for x in (rep_rule.get("addr") or []))
                    if rs or ra:
                        rep_part += f" xưng={rs} gọi={ra}"
            tag_parts.append(rep_part)
        return " | ".join(tag_parts)

    def render_batch(batch_idx: int, group: list[SrtBlock], ctx_blocks: list[SrtBlock]) -> str:
        header = (
            f"# Batch {batch_idx}/{len(batches)} "
            f"(blocks {group[0].index}-{group[-1].index}, {len(group)} items, "
            f"skipped {skipped} music/credit — dịch đủ {len(group)} block, không bỏ null/\"\")"
        )
        lines = [header]

        mem_path_str = getattr(args, "memory", None)
        if mem_path_str:
            mem_p = Path(mem_path_str).expanduser().resolve()
            if mem_p.is_file():
                try:
                    mem = json.loads(mem_p.read_text(encoding="utf-8-sig"))
                    if isinstance(mem, dict):
                        lines.append("# Discourse Memory (TTA):")
                        if mem.get("recent_summary"):
                            lines.append(f"#   Summary: {mem['recent_summary']}")
                        for ch, samples in list((mem.get("style_samples") or {}).items())[:6]:
                            if samples:
                                lines.append(f"#   Voice[{ch}]: " + " | ".join(str(s) for s in samples[-2:]))
                        if mem.get("terms_delta"):
                            lines.append("#   Recent terms: " + ", ".join(str(t) for t in mem["terms_delta"][-12:]))
                except json.JSONDecodeError as exc:
                    print(f"[WARN] Không đọc được --memory ({mem_p.name}): {exc}", file=sys.stderr)

        # Khối nhận diện nhân vật & bảng rút gọn các cặp A→B xuất hiện trong batch này
        if dmap and matrix:
            active_chars: set[str] = set()
            active_rules: dict[tuple[str, str, str, str], dict] = {}
            batch_unverified: list[int] = []
            for b in group:
                entry = lines_map.get(b.index)
                if not entry or not (entry.get("from") and entry.get("to")):
                    batch_unverified.append(b.index)
                    continue
                if entry.get("multi_speaker") and not (entry.get("reply_from") and entry.get("reply_to")):
                    batch_unverified.append(b.index)
                if str(entry.get("confidence") or "").strip().lower() in ("low", "pending"):
                    batch_unverified.append(b.index)
                sc = scenes_by_id.get(str(entry.get("scene") or ""), {})
                mode = str(entry.get("mode") or sc.get("mode") or "default").lower()
                for pf, pt in (
                    (entry.get("from"), entry.get("to")),
                    (entry.get("reply_from"), entry.get("reply_to")),
                ):
                    if pf and pt:
                        active_chars.add(str(pf).upper())
                        active_chars.add(str(pt).upper())
                        rule = resolve_pronoun_rule(matrix, str(pf), str(pt), mode=mode, block_idx=b.index)
                        if rule:
                            active_rules[(str(pf).upper(), str(pt).upper(), mode, str(rule.get("rule_key") or ""))] = rule
            chars_meta = matrix.get("characters") or {}
            anchor_lines = []
            for cid in sorted(active_chars):
                info = chars_meta.get(cid)
                if not info:
                    continue
                bits = [str(info.get("name") or cid)]
                ga = " ".join(x for x in (str(info.get("gender") or ""), f"~{info['age']}" if info.get("age") else "") if x)
                if ga:
                    bits.append(ga)
                if info.get("appearance"):
                    bits.append(str(info["appearance"]))
                if info.get("disguises"):
                    bits.append(f"cải trang: {info['disguises']}")
                if info.get("aliases"):
                    bits.append("alias: " + "/".join(str(a) for a in info["aliases"]))
                anchor_lines.append(f"#   {cid}: " + " | ".join(bits))
            if anchor_lines:
                lines.append("# Character visual anchors:")
                lines.extend(anchor_lines)
            if active_rules:
                lines.append("# Active pronoun rules (LOCKED — không đổi nếu không có biến cố):")
                for (fr, to, mode, _rkey), rule in sorted(active_rules.items()):
                    s = "/".join(str(x) for x in (rule.get("self") or []))
                    a = "/".join(str(x) for x in (rule.get("addr") or []))
                    fb = ", ".join(
                        f"{p[0]}–{p[1]}" if isinstance(p, (list, tuple)) else str(p)
                        for p in (rule.get("forbid") or [])
                    )
                    fb_str = f" | cấm: {fb}" if fb else ""
                    br_str = ""
                    if rule.get("from_block") is not None or rule.get("to_block") is not None:
                        br_str = f", block {rule.get('from_block', '*')}..{rule.get('to_block', '*')}"
                    rsn = str(rule.get("change_reason") or rule.get("reason") or rule.get("event") or "").strip()
                    rsn_str = f" | lý do đổi: {rsn}" if rsn else ""
                    lines.append(f"#   {fr}→{to} [{mode}{br_str}]: tự xưng={s}, gọi={a}{fb_str}{rsn_str}")
            if matrix.get("unjustified_changes") or batch_unverified:
                lines.append("# Pronoun lock warnings:")
                for um in (matrix.get("unjustified_changes") or []):
                    lines.append(f"#   [WARN] {um}")
                if batch_unverified:
                    lines.append(f"#   [WARN] Chưa khóa/độ tin cậy thấp ở block: {batch_unverified[:15]}")

        if ctx_blocks:
            lines.append("# --- Ngữ cảnh gối đầu (chỉ đọc, không dịch lại) ---")
            for cb in ctx_blocks:
                ctext = " / ".join(ln.strip() for ln in cb.text.splitlines() if ln.strip())
                stag = format_speaker_tag(cb)
                stag_str = f" ({stag})" if stag else ""
                lines.append(f"[CTX] {cb.index:04d}{stag_str} {ctext}")
            lines.append("# --- Bắt đầu dịch ---")

        prev_end: int | None = ctx_blocks[-1].end_ms if ctx_blocks else None
        for b in group:
            prev_gap = None if prev_end is None else (b.start_ms - prev_end)
            gap_str = "---" if prev_gap is None else f"{prev_gap}ms"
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
            for rk in detect_pronoun_risks(b.text, prev_gap):
                flags.append(f"risk:{rk}")
            stag = format_speaker_tag(b)
            stag_prefix = f"<{stag}> " if stag else ""
            suffix = f" | FLAGS: {','.join(flags)}" if flags else ""
            lines.append(
                f"{b.index:04d} [{fmt_ms(b.start_ms)}-->{fmt_ms(b.end_ms)} gap={gap_str}] "
                f"{stag_prefix}{compact_text}{suffix}"
            )
        return "\n".join(lines) + "\n"

    def get_ctx(batch_idx: int) -> list[SrtBlock]:
        if args.context <= 0 or batch_idx <= 1:
            return []
        prev_group = batches[batch_idx - 2]
        return prev_group[-args.context:]

    if getattr(args, "strict_map", False):
        if not dmap:
            print("Lỗi: --strict-map yêu cầu truyền kèm --dialogue-map.", file=sys.stderr)
            return 1
        bad_blocks: list[int] = []
        target_batches = [batches[args.batch_num - 1]] if args.batch_num is not None else batches
        for grp in target_batches:
            for b in grp:
                ent = lines_map.get(b.index)
                if not ent or not (ent.get("from") and ent.get("to")):
                    bad_blocks.append(b.index)
                elif ent.get("multi_speaker") and not (ent.get("reply_from") and ent.get("reply_to")):
                    bad_blocks.append(b.index)
                elif str(ent.get("confidence") or "").strip().lower() in ("low", "pending"):
                    bad_blocks.append(b.index)
        if bad_blocks:
            print(
                f"Lỗi (--strict-map): {len(bad_blocks)} block chưa khóa người nói hoặc độ tin cậy low/pending: "
                f"{bad_blocks[:20]}",
                file=sys.stderr,
            )
            return 1
        if matrix and matrix.get("unjustified_changes"):
            print(
                "Lỗi (--strict-map): pronoun-matrix có thay đổi xưng hô chưa ghi change_reason:\n  - "
                + "\n  - ".join(matrix["unjustified_changes"]),
                file=sys.stderr,
            )
            return 1

    if args.batch_num is not None:
        if not (1 <= args.batch_num <= len(batches)):
            print(f"Lỗi: --batch-num phải nằm trong 1..{len(batches)}.", file=sys.stderr)
            return 1
        print(render_batch(args.batch_num, batches[args.batch_num - 1], get_ctx(args.batch_num)), end="")
        return 0

    if args.out_dir:
        out_dir = Path(args.out_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"Đã xuất {len(batches)} batch vào {out_dir} (bỏ qua {skipped} nhạc/credit):")
        for idx, group in enumerate(batches, start=1):
            out_file = out_dir / f"batch_{idx:02d}.txt"
            out_file.write_text(render_batch(idx, group, get_ctx(idx)), encoding="utf-8")
            print(f"  {out_file.name}: block {group[0].index:04d}-{group[-1].index:04d} ({len(group)} dòng)")
        return 0

    print(f"Tổng số: {len(blocks)} block thoại ({len(batches)} batch <= {args.batch}), bỏ qua {skipped} nhạc/credit.")
    for idx, group in enumerate(batches, start=1):
        print(f"  Batch {idx}: block {group[0].index:04d}-{group[-1].index:04d} ({len(group)} dòng)")
    return 0


def probe_media_info(mkv_path: Path) -> dict:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        print("Lỗi: Chưa tìm thấy `ffprobe` trong PATH (thường đi kèm với `ffmpeg`).", file=sys.stderr)
        sys.exit(1)
    cmd = [
        ffprobe_bin, "-v", "error",
        "-show_entries",
        "format=start_time,duration:stream=index,codec_type,codec_name,start_time,avg_frame_rate,r_frame_rate:stream_tags=language,title:stream_disposition=hearing_impaired,forced,default",
        "-of", "json", str(mkv_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        print(f"Lỗi ffprobe: {res.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(res.stdout or "{}")


def _parse_sec_ms(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value) * 1000))
    except (TypeError, ValueError):
        return None


def probe_subtitle_streams(mkv_path: Path) -> list[dict]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        print("Lỗi: Chưa tìm thấy `ffprobe` trong PATH (thường đi kèm với `ffmpeg`).", file=sys.stderr)
        sys.exit(1)
    cmd = [
        ffprobe_bin, "-v", "error", "-select_streams", "s",
        "-show_entries", "stream=index,codec_name,start_time:stream_tags=language,title:stream_disposition=hearing_impaired,forced,default",
        "-of", "json", str(mkv_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        print(f"Lỗi ffprobe: {res.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(res.stdout or "{}").get("streams", [])


def probe_stream_sync_offsets(mkv_path: Path, sub_stream_idx: int | None = None) -> tuple[int | None, int | None, int | None]:
    """Trả về (duration_ms, ref_av_start_ms, sub_start_ms) từ ffprobe."""
    info = probe_media_info(mkv_path)
    fmt = info.get("format") or {}
    dur_ms = _parse_sec_ms(fmt.get("duration"))
    streams = info.get("streams") or []
    ref_start: int | None = None
    sub_start: int | None = None
    for s in streams:
        st_ms = _parse_sec_ms(s.get("start_time"))
        stype = s.get("codec_type")
        if stype == "video" and ref_start is None and st_ms is not None:
            ref_start = st_ms
        elif stype == "audio" and ref_start is None and st_ms is not None:
            ref_start = st_ms
        if sub_stream_idx is not None and s.get("index") == sub_stream_idx:
            sub_start = st_ms
    return dur_ms, ref_start, sub_start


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
        if getattr(args, "fallback_sdh", False):
            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH.", file=sys.stderr)
                return 1
            scripts_dir = str(Path(__file__).resolve().parent)
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import sdh_to_eng  # noqa: E402

            out_path = Path(args.out).expanduser().resolve() if args.out else mkv_path.with_name(mkv_path.stem + ".eng.srt")
            print(
                "  [WARN] Không có track eng thường — chuyển sang phương án dự phòng SDH -> .eng.srt sạch "
                "bằng `sdh_to_eng.py` (tự xóa .sdh.srt tạm).",
                file=sys.stderr,
            )
            return sdh_to_eng.process_mkv(ffmpeg_bin, mkv_path, out_path, delete_sdh_now=True, dry_run=False)

        print(
            "Lỗi: Không tìm thấy track phụ đề tiếng Anh thường (non-SDH, không forced, dạng text). "
            "Tuyệt đối không tự lấy bản SDH!\n"
            "Gợi ý: nếu file chỉ có SDH và bạn muốn tự làm sạch thành .eng.srt, "
            "chạy lại với `--fallback-sdh` hoặc dùng `scripts/sdh_to_eng.py`.\n"
            "Danh sách track hiện có:",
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
    if chosen.get("start_time") is not None:
        sub_ms = _parse_sec_ms(chosen.get("start_time"))
        if sub_ms is not None and abs(sub_ms) > 20:
            print(
                f"  [WARN] Track phụ đề có start_time={chosen.get('start_time')}s ({sub_ms:+d}ms). "
                f"Kiểm tra đồng bộ với video bằng `sync-check` trước khi dịch!",
                file=sys.stderr,
            )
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
    """Trả về danh sách (abs_start_ms, abs_end_ms, dur_s) trong cửa sổ thời gian (bỏ giải mã video)."""
    cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner",
        "-ss", fmt_ms(start_ms).replace(",", "."),
        "-to", fmt_ms(end_ms).replace(",", "."),
        "-i", str(mkv_path),
        "-vn",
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
    if len(starts) > len(ends):
        abs_s = start_ms + int(round(starts[-1] * 1000))
        if end_ms - abs_s >= int(round(min_dur * 1000)):
            hits.append((abs_s, end_ms, (end_ms - abs_s) / 1000.0))
    return hits


def invert_silences_to_speech(
    win_start: int,
    win_end: int,
    silences: list[tuple[int, int, float]],
) -> list[tuple[int, int]]:
    """Chuyển danh sách khoảng lặng thành danh sách đoạn có âm thanh/thoại trong [win_start, win_end]."""
    clipped = sorted(
        (max(win_start, s), min(win_end, e))
        for s, e, _ in silences
        if min(win_end, e) > max(win_start, s)
    )
    speech: list[tuple[int, int]] = []
    cur = win_start
    for s, e in clipped:
        if s > cur:
            speech.append((cur, s))
        cur = max(cur, e)
    if cur < win_end:
        speech.append((cur, win_end))
    return speech


def overlap_ms(a_start: int, a_end: int, intervals: list[tuple[int, int]]) -> int:
    total = 0
    for s, e in intervals:
        if e <= a_start:
            continue
        if s >= a_end:
            break
        total += min(a_end, e) - max(a_start, s)
    return total


def score_offset(
    blocks: list[SrtBlock],
    speech_intervals: list[tuple[int, int]],
    offset_ms: int,
    win_start: int,
    win_end: int,
) -> tuple[float, int]:
    """Trả về (điểm Youden J = P(tiếng|có sub) - P(tiếng|không sub), tổng ms sub trong cửa sổ).

    Dùng hiệu hai tỷ lệ giúp tránh bị đánh lừa bởi các đoạn nhạc nền to ở cuối tập.
    """
    win_len = win_end - win_start
    if win_len <= 0:
        return 0.0, 0
    speech_total = sum(e - s for s, e in speech_intervals)
    sub_total = 0
    hit_total = 0
    for b in blocks:
        s = b.start_ms + offset_ms
        e = b.end_ms + offset_ms
        cs = max(win_start, s)
        ce = min(win_end, e)
        if ce <= cs:
            continue
        sub_total += ce - cs
        hit_total += overlap_ms(cs, ce, speech_intervals)
    non_sub = win_len - sub_total
    if sub_total == 0 or non_sub <= 0:
        return 0.0, 0
    tpr = hit_total / sub_total
    fpr = (speech_total - hit_total) / non_sub
    return tpr - fpr, sub_total


def analyze_alignment(
    vi_blocks: list[SrtBlock],
    en_clean: list[SrtBlock],
) -> dict:
    """Đối chiếu đồng bộ toàn tập giữa .vi.srt và .eng.srt (đã lọc nhạc/credit)."""
    if not vi_blocks or not en_clean:
        return {
            "start_exact": 0,
            "end_exact": 0,
            "en_covered": 0,
            "en_total": len(en_clean),
            "en_coverage_pct": 0.0,
            "unmatched_en": [],
            "orphan_vi": [],
            "median_diff_ms": 0,
            "first_q_diff_ms": 0,
            "last_q_diff_ms": 0,
            "drift_ms": 0,
            "max_abs_diff_ms": 0,
        }

    en_starts = sorted(b.start_ms for b in en_clean)
    en_ends = {b.end_ms for b in en_clean}
    en_starts_set = set(en_starts)

    start_exact = 0
    end_exact = 0
    signed_diffs: list[int] = []
    orphan_vi: list[int] = []

    en_intervals = [(b.start_ms, b.end_ms) for b in en_clean]
    for vb in vi_blocks:
        if vb.start_ms in en_starts_set or any((vb.start_ms + d) in en_starts_set for d in (-1, 1)):
            start_exact += 1
        if vb.end_ms in en_ends or any((vb.end_ms + d) in en_ends for d in (-1, 1)):
            end_exact += 1

        pos = bisect.bisect_left(en_starts, vb.start_ms)
        cands: list[int] = []
        if pos < len(en_starts):
            cands.append(vb.start_ms - en_starts[pos])
        if pos > 0:
            cands.append(vb.start_ms - en_starts[pos - 1])
        signed_diffs.append(min(cands, key=abs))

        if overlap_ms(vb.start_ms, vb.end_ms, en_intervals) == 0:
            orphan_vi.append(vb.index)

    vi_intervals = sorted((b.start_ms, b.end_ms) for b in vi_blocks)
    unmatched_en = [
        eb.index for eb in en_clean
        if overlap_ms(eb.start_ms, eb.end_ms, vi_intervals) == 0
    ]

    median_diff = int(round(statistics.median(signed_diffs)))
    q = max(1, len(signed_diffs) // 4)
    first_q = int(round(statistics.median(signed_diffs[:q])))
    last_q = int(round(statistics.median(signed_diffs[-q:])))
    return {
        "start_exact": start_exact,
        "end_exact": end_exact,
        "en_covered": len(en_clean) - len(unmatched_en),
        "en_total": len(en_clean),
        "en_coverage_pct": (len(en_clean) - len(unmatched_en)) * 100.0 / len(en_clean),
        "unmatched_en": unmatched_en,
        "orphan_vi": orphan_vi,
        "median_diff_ms": median_diff,
        "first_q_diff_ms": first_q,
        "last_q_diff_ms": last_q,
        "drift_ms": last_q - first_q,
        "max_abs_diff_ms": max(abs(d) for d in signed_diffs),
    }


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
        seg_end = min(end_ms - 1, max(cur + 1, mid - left_gap))
        windows.append((cur, seg_end))
        cur = min(end_ms - 1, max(seg_end, mid + right_gap))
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
        extra_compounds = load_extra_compounds(
            Path(args.compound_dict) if getattr(args, "compound_dict", None) else None
        )
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp cụm từ bảo vệ: {exc}", file=sys.stderr)
        return 1

    shots_data: dict | None = None
    shots_path_str = getattr(args, "shots", None)
    if shots_path_str and (getattr(args, "snap_shots", False) or getattr(args, "snap_2frame", False)):
        sp = Path(shots_path_str).expanduser().resolve()
        if not sp.is_file():
            print(f"Lỗi: Không tìm thấy file --shots: {sp}", file=sys.stderr)
            return 1
        try:
            loaded_shots = json.loads(sp.read_text(encoding="utf-8-sig"))
            if not isinstance(loaded_shots, dict):
                raise ValueError("shot_cuts.json phải là JSON object.")
            shots_data = loaded_shots
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"Lỗi đọc --shots: {exc}", file=sys.stderr)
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
    try:
        raw_data = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Lỗi đọc file JSON bản dịch: {exc}", file=sys.stderr)
        return 1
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
        ordered = sorted(indices)
        for idx in ordered:
            if idx not in eng_by_idx:
                return f"Thao tác {kind} tham chiếu block không tồn tại: {idx}"
            if idx in consumed:
                return f"Block {idx} bị dùng trùng ở nhiều thao tác merge/split/rebalance."
        if kind in ("merge", "rebalance"):
            # Chặn gộp/tái cân bằng nhảy cóc qua block thoại ở giữa (dễ gây mất thoại & lệch sub)
            for b in eng_blocks:
                if ordered[0] < b.index < ordered[-1] and b.index not in ordered:
                    is_skip_ok = CREDIT_RE.search(strip_tags(b.text)) or is_pure_music(b.text)
                    if not is_skip_ok:
                        return (
                            f"Thao tác {kind} {ordered} nhảy qua block thoại {b.index} ở giữa "
                            f"(nguy cơ mất thoại và lệch video)."
                        )
        first = ordered[0]
        consumed.update(ordered)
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

    # Dò silencedetect song song trước cho mọi thao tác split/rebalance thiếu `times`
    prefetched_silences: dict[tuple[int, int], list[tuple[int, int, float]]] = {}
    if ffmpeg_bin and mkv_path:
        win_reqs: list[tuple[int, int]] = []
        seen_wins: set[tuple[int, int]] = set()
        for first_idx, (kind, item) in ops_by_first.items():
            if kind not in ("split", "rebalance") or item.get("times") is not None:
                continue
            if kind == "split":
                w = (eng_by_idx[first_idx].start_ms, eng_by_idx[first_idx].end_ms)
            else:
                grp = [eng_by_idx[i] for i in item["blocks"]]
                w = (grp[0].start_ms, grp[-1].end_ms)
            if w not in seen_wins:
                seen_wins.add(w)
                win_reqs.append(w)
        if len(win_reqs) == 1:
            ws, we = win_reqs[0]
            prefetched_silences[(ws, we)] = detect_silences(ffmpeg_bin, mkv_path, ws, we, args.noise, args.min_dur)
        elif len(win_reqs) > 1:
            max_w = max(1, min(4, os.cpu_count() or 2, len(win_reqs)))
            with ThreadPoolExecutor(max_workers=max_w) as pool:
                futs = [
                    ((ws, we), pool.submit(detect_silences, ffmpeg_bin, mkv_path, ws, we, args.noise, args.min_dur))
                    for ws, we in win_reqs
                ]
                for key, fut in futs:
                    prefetched_silences[key] = fut.result()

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
            if not args.allow_time_overflow:
                if windows[0][0] < start_ms - 50 or windows[-1][1] > end_ms + 50:
                    raise ValueError(
                        f"Mốc 'times' vượt ngoài biên block gốc "
                        f"[{fmt_ms(start_ms)} --> {fmt_ms(end_ms)}]: {windows} "
                        f"(thêm --allow-time-overflow nếu cố ý nới)."
                    )
        else:
            silences = prefetched_silences.get((start_ms, end_ms))
            windows = split_window_times(
                start_ms, end_ms, parts, int(item.get("gap_ms", args.gap_ms)), silences
            )
        out_parts: list[SrtBlock] = []
        for (ws, we), ptext in zip(windows, parts):
            txt = (
                wrap_single_text(
                    ptext,
                    max_line=args.max_line,
                    protected_phrases=protected,
                    extra_compounds=extra_compounds,
                )
                if args.auto_wrap
                else ptext
            )
            out_parts.append(SrtBlock(0, ws, we, txt))
        return out_parts

    out: list[SrtBlock] = []
    missing = []
    empty_dialogue: list[tuple[int, str]] = []
    speaker_drop_warns: list[str] = []
    skipped = 0
    rm_m_en = 0
    rm_c_en = 0
    merged_n = 0
    split_n = 0
    rebal_n = 0
    sync_warnings: list[str] = []
    dialogue_en_total = sum(1 for eb in eng_blocks if not is_non_dialogue_block(eb.text))
    dialogue_en_covered = 0

    try:
        for b in eng_blocks:
            if b.index in ops_by_first:
                kind, item = ops_by_first[b.index]
                if kind == "merge":
                    grp = [eng_by_idx[i] for i in item["blocks"]]
                    dialogue_en_covered += sum(1 for gb in grp if not is_non_dialogue_block(gb.text))
                    max_gap_in_grp = max(
                        (grp[k + 1].start_ms - grp[k].end_ms for k in range(len(grp) - 1)),
                        default=0,
                    )
                    total_dur = grp[-1].end_ms - grp[0].start_ms
                    if max_gap_in_grp > 1500:
                        sync_warnings.append(
                            f"merge {item['blocks']} qua khoảng nghỉ dài {max_gap_in_grp}ms (dễ lệch cảnh)"
                        )
                    if total_dur > 8000:
                        sync_warnings.append(
                            f"merge {item['blocks']} có thời lượng {total_dur}ms (> 8s)"
                        )
                    txt = str(item["text"]).strip()
                    if any(is_multi_speaker(cb.text) for cb in clean_blocks(grp)[0]) and "\n" not in txt:
                        speaker_drop_warns.append(
                            f"merge {item['blocks']}: gốc có thoại 2 người nhưng bản dịch chỉ có 1 dòng"
                        )
                    if args.auto_wrap:
                        txt = wrap_single_text(
                            txt,
                            max_line=args.max_line,
                            protected_phrases=protected,
                            extra_compounds=extra_compounds,
                        )
                    out.append(SrtBlock(grp[0].index, grp[0].start_ms, grp[-1].end_ms, txt))
                    merged_n += 1
                elif kind == "split":
                    if not is_non_dialogue_block(b.text):
                        dialogue_en_covered += 1
                    out.extend(resolve_parts(b.start_ms, b.end_ms, item))
                    split_n += 1
                else:
                    grp = [eng_by_idx[i] for i in item["blocks"]]
                    dialogue_en_covered += sum(1 for gb in grp if not is_non_dialogue_block(gb.text))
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
                if is_non_dialogue_block(b.text) or getattr(args, "allow_empty", False):
                    skipped += 1
                    continue
                preview = re.sub(r"\s+", " ", strip_tags(b.text)).strip()
                if len(preview) > 55:
                    preview = preview[:52] + "..."
                empty_dialogue.append((b.index, preview))
                continue
            text = str(val).strip()
            if not is_non_dialogue_block(b.text):
                dialogue_en_covered += 1
                en_clean_one, _, _, _ = clean_blocks([b])
                if en_clean_one and is_multi_speaker(en_clean_one[0].text) and "\n" not in text:
                    speaker_drop_warns.append(
                        f"block {b.index}: gốc có thoại 2 người nhưng bản dịch chỉ có 1 dòng"
                    )
            if args.auto_wrap:
                text = wrap_single_text(
                    text,
                    max_line=args.max_line,
                    protected_phrases=protected,
                    extra_compounds=extra_compounds,
                )
            out.append(SrtBlock(b.index, b.start_ms, b.end_ms, text))
    except ValueError as exc:
        print(f"Lỗi chia timeline: {exc}", file=sys.stderr)
        return 1

    if missing:
        print(f"Lỗi: Thiếu bản dịch cho {len(missing)} block: {missing[:20]}", file=sys.stderr)
        return 1
    if empty_dialogue:
        print(
            f"Lỗi: Có {len(empty_dialogue)} block thoại bị bỏ trống/null "
            f"(dịch đủ hoặc thêm --allow-empty nếu cố ý bỏ):",
            file=sys.stderr,
        )
        for idx, prev in empty_dialogue[:20]:
            print(f"  #{idx:04d}: {prev!r}", file=sys.stderr)
        return 1

    if args.auto_clean:
        out, rm_m, rm_c, st_m = clean_blocks(out)
        print(
            f"Đã lọc tự động: xóa {rm_m_en + rm_m} nhạc, {rm_c_en + rm_c} credit, "
            f"tách {st_m} dòng nhạc trộn."
        )

    if merged_n or split_n or rebal_n:
        print(f"Đã áp dụng thao tác: {merged_n} ghép, {split_n} tách, {rebal_n} tái cân bằng.")

    if shots_data is not None:
        cuts = [int(c) for c in (shots_data.get("cuts_ms") or [])]
        fps_val = float(shots_data.get("fps") or 23.976)
        out, snapped_n, gapped_n = snap_blocks_to_shots(
            out, cuts, fps=fps_val,
            snap_shots=bool(getattr(args, "snap_shots", False)),
            snap_2frame=bool(getattr(args, "snap_2frame", False)),
        )
        print(f"Đã snap chuẩn Netflix ({fps_val:.3f}fps): {snapped_n} cú cắt cảnh, {gapped_n} khe 2-frame.")

    # Kiểm tra an toàn thứ tự/chồng lấn sau mọi bước chỉnh mốc (kể cả snap) trước khi ghi file
    prev_end = -1
    for pos, ob in enumerate(out, start=1):
        if ob.start_ms >= ob.end_ms:
            print(
                f"Lỗi timeline ở block đầu ra {pos}: start >= end ({fmt_ms(ob.start_ms)} --> {fmt_ms(ob.end_ms)})",
                file=sys.stderr,
            )
            return 1
        if ob.start_ms < prev_end:
            print(
                f"Lỗi chồng lấn timeline ở block đầu ra {pos}: "
                f"{fmt_ms(ob.start_ms)} < {fmt_ms(prev_end)}",
                file=sys.stderr,
            )
            return 1
        prev_end = ob.end_ms

    for sw in sync_warnings:
        print(f"  [WARN] {sw}", file=sys.stderr)
    for mw in speaker_drop_warns:
        print(f"  [WARN] {mw}", file=sys.stderr)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_srt(out_path, out)
    cov_pct = (dialogue_en_covered * 100.0 / dialogue_en_total) if dialogue_en_total else 100.0
    print(
        f"Đã xuất: {out_path} ({len(out)} block, phủ thoại EN: {dialogue_en_covered}/{dialogue_en_total} "
        f"({cov_pct:.1f}%), bỏ qua {skipped} block rỗng/null, đánh số 1..{len(out)})"
    )
    return 0


def cmd_shift(args: argparse.Namespace) -> int:
    srt_path = Path(args.srt).expanduser().resolve()
    if not srt_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {srt_path}", file=sys.stderr)
        return 1

    scale = float(args.scale)
    if args.from_fps is not None or args.to_fps is not None:
        if args.from_fps is None or args.to_fps is None or args.from_fps <= 0 or args.to_fps <= 0:
            print("Lỗi: Cần truyền cả --from-fps và --to-fps (> 0).", file=sys.stderr)
            return 1
        scale *= args.from_fps / args.to_fps
    if scale <= 0:
        print("Lỗi: --scale phải > 0.", file=sys.stderr)
        return 1

    blocks, _, _ = read_srt(srt_path)
    if not blocks:
        print("Lỗi: File .srt rỗng hoặc không parse được.", file=sys.stderr)
        return 1

    out: list[SrtBlock] = []
    clamped = 0
    for b in blocks:
        ns = int(round(b.start_ms * scale)) + args.offset_ms
        ne = int(round(b.end_ms * scale)) + args.offset_ms
        if ns < 0:
            clamped += 1
            dur = max(1, ne - ns)
            ns = 0
            ne = dur
        if ne <= ns:
            ne = ns + 1
        out.append(SrtBlock(b.index, ns, ne, b.text))

    out_path = (
        srt_path
        if args.in_place
        else (Path(args.out).expanduser().resolve() if args.out else srt_path.with_name(srt_path.stem + ".shift.srt"))
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_srt(out_path, out)
    extra = f", kẹp 0ms={clamped}" if clamped else ""
    print(f"Đã dịch mốc thời gian (offset={args.offset_ms:+d}ms, scale={scale:.6f}{extra}) -> {out_path}")
    return 0


def extract_pcm_window(
    ffmpeg_bin: str,
    mkv_path: Path,
    start_ms: int,
    end_ms: int,
    sample_rate: int = 8000,
) -> bytes:
    """Trích audio mono đã lọc dải tần giọng nói (300–3400 Hz) dạng s16le PCM."""
    cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-ss", fmt_ms(start_ms).replace(",", "."),
        "-to", fmt_ms(end_ms).replace(",", "."),
        "-i", str(mkv_path),
        "-vn",
        "-af", f"highpass=f=300,lowpass=f=3400,aresample={sample_rate}",
        "-ac", "1",
        "-f", "s16le",
        "pipe:1",
    ]
    res = subprocess.run(cmd, capture_output=True, check=False)
    return res.stdout if res.returncode == 0 else b""


def compute_onset_envelope(
    pcm_bytes: bytes,
    sample_rate: int = 8000,
    frame_ms: int = 20,
) -> list[float]:
    """Tính đường bao khởi phát năng lượng giọng nói (speech onset) từng khung frame_ms."""
    if not pcm_bytes or len(pcm_bytes) < 4:
        return []
    usable = (len(pcm_bytes) // 2) * 2
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if sys.byteorder != "little":
        samples.byteswap()
    hop = max(1, int(sample_rate * frame_ms / 1000))
    log_rms: list[float] = []
    for i in range(0, len(samples) - hop + 1, hop):
        chunk = samples[i : i + hop]
        s2 = 0
        for v in chunk:
            s2 += v * v
        rms = math.sqrt(s2 / hop)
        log_rms.append(math.log1p(rms))
    if len(log_rms) < 3:
        return [0.0] * len(log_rms)
    onset = [0.0, 0.0]
    for t in range(2, len(log_rms)):
        onset.append(max(0.0, log_rms[t] - log_rms[t - 2]))
    med = statistics.median(onset)
    return [max(0.0, v - med) for v in onset]


def score_onset_offset(
    blocks: list[SrtBlock],
    onset_env: list[float],
    offset_ms: int,
    win_start: int,
    win_end: int,
    frame_ms: int = 20,
    tol_ms: int = 120,
) -> tuple[float, int]:
    """Cross-correlation giữa mốc bắt đầu câu thoại (start_ms) và speech onset envelope."""
    n = len(onset_env)
    if n == 0:
        return 0.0, 0
    rad = max(1, tol_ms // frame_ms)
    score_sum = 0.0
    count = 0
    for b in blocks:
        s = b.start_ms + offset_ms
        if win_start + tol_ms <= s <= win_end - tol_ms:
            center = int(round((s - win_start) / frame_ms))
            lo = max(0, center - rad)
            hi = min(n, center + rad + 1)
            if lo < hi:
                # Ưu tiên đỉnh onset gần tâm (trọng số tam giác)
                best_val = 0.0
                for idx in range(lo, hi):
                    w = 1.0 - (abs(idx - center) / (rad + 1.0))
                    val = onset_env[idx] * w
                    if val > best_val:
                        best_val = val
                score_sum += best_val
                count += 1
    if count == 0:
        return 0.0, 0
    return score_sum / count, count


def load_glossary_and_typos(
    show_spec: Path | None = None,
    season_spec: Path | None = None,
    ep_spec: Path | None = None,
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Nạp bảng glossary EN→VI và typo_map từ 3 lớp spec (ep ghi đè season ghi đè show)."""
    terms: dict[str, list[str]] = {}
    typos: dict[str, str] = {}
    for spec_path in (show_spec, season_spec, ep_spec):
        if spec_path is None:
            continue
        p = spec_path.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Không tìm thấy file spec: {p}")
        text = p.read_text(encoding="utf-8-sig")
        in_section = False
        for line in text.splitlines():
            heading = re.match(r"^#{1,6}\s+(.*)$", line)
            if heading:
                in_section = bool(SPEC_TERM_SECTION_RE.search(heading.group(1)))
                continue
            if not in_section or "→" not in line:
                continue
            lhs, rhs = line.split("→", 1)
            lhs_spans = re.findall(r"`([^`]+)`", lhs)
            rhs_spans = re.findall(r"`([^`]+)`", rhs)
            if lhs_spans and rhs_spans:
                en_key = re.sub(r"\s*\([^)]*\)", "", lhs_spans[0]).strip()
                if len(en_key) >= 3:
                    clean_vi = [s.strip() for s in rhs_spans if s.strip()]
                    if clean_vi:
                        terms[en_key] = clean_vi

        for raw_block in GLOSSARY_FENCED_RE.findall(text):
            data = json.loads(raw_block)
            if isinstance(data, dict):
                for k, v in (data.get("terms") or {}).items():
                    vals = [str(x).strip() for x in v] if isinstance(v, list) else [str(v).strip()]
                    terms[str(k).strip()] = [x for x in vals if x]
                for tk, tv in (data.get("typos") or {}).items():
                    typos[str(tk).strip()] = str(tv).strip()
    return terms, typos


def find_translation_gaps(
    vi_blocks: list[SrtBlock],
    orig_clean: list[SrtBlock] | None,
    terms: dict[str, list[str]] | None = None,
) -> list[tuple[int, tuple[int, ...], str, str]]:
    """Phát hiện dấu hiệu dịch hụt/bỏ sót dòng so với bản gốc tiếng Anh đã lọc nhạc/credit.

    Trả về danh sách (vi_block_index, orig_indices, issue_type, detail):
    - MISSING_SPEAKER_LINE: gốc có >= 2 dòng thoại '- ' nhưng bản dịch chỉ còn 1 dòng.
    - UNDER_TRANSLATED: bản dịch ngắn bất thường (< 42%) kể cả khi xét ±1 block lân cận (lọc rebalance).
    - UNTRANSLATED_COPY: giữ nguyên câu gốc >= 2 từ có từ thường tiếng Anh (bỏ qua tên riêng/số).
    """
    if not vi_blocks or not orig_clean:
        return []
    eb_map = {b.index: b for b in orig_clean}
    known_keys = {k.lower() for k in (terms or {})}

    groups: list[tuple[tuple[int, ...], list[SrtBlock]]] = []
    for vb in vi_blocks:
        idxs = tuple(_map_vi_block_to_orig_indices(vb, orig_clean))
        if groups and groups[-1][0] == idxs:
            groups[-1][1].append(vb)
        else:
            groups.append((idxs, [vb]))

    hits: list[tuple[int, tuple[int, ...], str, str]] = []
    for gi, (idxs, vlist) in enumerate(groups):
        en_parts = [eb_map[i] for i in idxs if i in eb_map]
        if not en_parts:
            continue
        en_txt = " ".join(re.sub(r"\s+", " ", strip_tags(x.text)).strip() for x in en_parts)
        vi_txt = " ".join(re.sub(r"\s+", " ", strip_tags(x.text)).strip() for x in vlist)

        if (
            any(is_multi_speaker(x.text) for x in en_parts)
            and len(vlist) == 1
            and not is_multi_speaker(vlist[0].text)
            and "\n" not in vlist[0].text
        ):
            hits.append((
                vlist[0].index,
                idxs,
                "MISSING_SPEAKER_LINE",
                f"gốc có thoại 2 người nhưng bản dịch chỉ còn 1 dòng (EN: {en_txt[:55]})",
            ))

        if len(en_txt) >= 40 and len(en_txt.split()) >= 7 and (len(vi_txt) / len(en_txt)) < 0.42:
            lo_g = max(0, gi - 1)
            hi_g = min(len(groups), gi + 2)
            nb_en_idxs = sorted({i for k in range(lo_g, hi_g) for i in groups[k][0] if i in eb_map})
            nb_en = " ".join(re.sub(r"\s+", " ", strip_tags(eb_map[i].text)).strip() for i in nb_en_idxs)
            nb_vi = " ".join(
                re.sub(r"\s+", " ", strip_tags(x.text)).strip()
                for k in range(lo_g, hi_g) for x in groups[k][1]
            )
            if nb_en and (len(nb_vi) / len(nb_en)) < 0.65:
                ratio = len(vi_txt) * 100.0 / len(en_txt)
                hits.append((
                    vlist[0].index,
                    idxs,
                    "UNDER_TRANSLATED",
                    f"nghi dịch hụt ({len(vi_txt)}/{len(en_txt)} ký tự = {ratio:.0f}%, EN: {en_txt[:55]})",
                ))

        if len(en_txt.split()) >= 2 and en_txt.lower() == vi_txt.lower():
            if en_txt.lower() not in known_keys and re.search(r"\b[a-z]{2,}\b", en_txt):
                hits.append((
                    vlist[0].index,
                    idxs,
                    "UNTRANSLATED_COPY",
                    f"giữ nguyên câu gốc tiếng Anh: {en_txt[:55]}",
                ))
    return hits


def run_submqm_qc(
    vi_blocks: list[SrtBlock],
    orig_blocks: list[SrtBlock] | None,
    terms: dict[str, list[str]],
    typos: dict[str, str],
    max_cps: float = 22.0,
    min_dur_ms: int = 833,
) -> list[dict]:
    """Quét SubMQM tự động xuất danh sách cờ nhỏ gọn phục vụ lượt Reflect & Refine."""
    orig_clean = clean_blocks(orig_blocks)[0] if orig_blocks else None
    orig_by_idx = {b.index: b for b in (orig_blocks or [])}
    gap_by_vi: dict[int, list[dict]] = {}
    for v_idx, _o_idxs, g_type, g_detail in find_translation_gaps(vi_blocks, orig_clean, terms):
        gap_by_vi.setdefault(v_idx, []).append({"type": g_type, "detail": g_detail})
    flags: list[dict] = []

    for vb in vi_blocks:
        plain = strip_tags(vb.text).strip()
        flat = re.sub(r"\s*\n\s*", " ", plain).strip()
        dur_ms = max(1, vb.end_ms - vb.start_ms)
        dur_s = dur_ms / 1000.0
        cps = len(flat) / dur_s
        block_issues: list[dict] = []
        block_issues.extend(gap_by_vi.get(vb.index) or [])

        if cps > max_cps and len(flat) > 10:
            target_chars = max(8, int(math.floor(dur_s * 20.0)))
            block_issues.append({
                "type": "HIGH_CPS",
                "detail": f"{cps:.1f} CPS > {max_cps:.1f} (rút gọn còn ~{target_chars} ký tự)",
            })
        if dur_ms < min_dur_ms and len(flat) > 8:
            block_issues.append({
                "type": "TOO_SHORT",
                "detail": f"thời lượng {dur_ms}ms < {min_dur_ms}ms (20 frame @ 24fps)",
            })
        for bad, good in typos.items():
            if re.search(rf"(?<!\w){re.escape(bad)}(?!\w)", flat, re.I):
                block_issues.append({"type": "TYPO_SOURCE", "detail": f"gặp '{bad}' -> chuẩn hóa '{good}'"})
        for pat, msg in CALQUE_PATTERNS:
            if re.search(pat, flat, re.I):
                block_issues.append({"type": "CALQUE_STYLE", "detail": msg})
        if flat.isascii() and len(re.findall(r"[A-Za-z]{2,}", flat)) >= 3:
            # Bỏ qua nếu toàn từ in hoa/tên riêng ngắn đã nằm trong glossary
            if not any(flat.lower() == k.lower() for k in terms):
                block_issues.append({"type": "ASCII_LEAK", "detail": "nghi sót câu tiếng Anh chưa dịch"})

        if orig_blocks:
            orig_idxs = _map_vi_block_to_orig_indices(vb, orig_blocks)
            en_text = " ".join(strip_tags(orig_by_idx[i].text) for i in orig_idxs if i in orig_by_idx)
            for en_term, vi_opts in terms.items():
                if not re.search(rf"(?<!\w){re.escape(en_term)}(?!\w)", en_text, re.I):
                    continue
                if not any(
                    re.search(rf"(?<!\w){re.escape(opt)}(?!\w)", flat, re.I)
                    for opt in vi_opts
                ):
                    block_issues.append({
                        "type": "GLOSSARY_MISS",
                        "detail": f"gốc có '{en_term}', VI thiếu: {' / '.join(vi_opts)}",
                    })

        if block_issues:
            flags.append({
                "block": vb.index,
                "time": f"{fmt_ms(vb.start_ms)} --> {fmt_ms(vb.end_ms)}",
                "text": flat,
                "issues": block_issues,
            })
    return flags


def parse_fps_str(raw: str | None) -> float:
    if not raw:
        return 23.976
    if "/" in raw:
        num, den = raw.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d > 0 else 23.976
        except ValueError:
            return 23.976
    try:
        v = float(raw)
        return v if v > 0 else 23.976
    except ValueError:
        return 23.976


def snap_blocks_to_shots(
    blocks: list[SrtBlock],
    cuts_ms: list[int],
    fps: float = 23.976,
    snap_shots: bool = True,
    snap_2frame: bool = True,
) -> tuple[list[SrtBlock], int, int]:
    """Áp dụng chuẩn Netflix: snap cú cắt cảnh (1–11 frame) và khép khe 2-frame."""
    if not blocks:
        return [], 0, 0
    frame_ms = 1000.0 / max(1.0, fps)
    two_f = int(round(2 * frame_ms))
    eleven_f = int(round(11 * frame_ms))
    min_dur = 500
    sorted_cuts = sorted(cuts_ms)
    out = [SrtBlock(b.index, b.start_ms, b.end_ms, b.text) for b in blocks]
    snapped = 0
    gapped = 0

    if snap_shots and sorted_cuts:
        for i, b in enumerate(out):
            prev_limit = (out[i - 1].end_ms + two_f) if i > 0 else 0
            next_limit = (out[i + 1].start_ms - two_f) if i + 1 < len(out) else 10**12
            # Snap start_ms vào cut gần nhất trong khoảng 1..11 frame
            pos = bisect.bisect_left(sorted_cuts, b.start_ms)
            for ci in (pos - 1, pos):
                if 0 <= ci < len(sorted_cuts):
                    cut = sorted_cuts[ci]
                    dist = abs(cut - b.start_ms)
                    if frame_ms * 0.5 <= dist <= eleven_f and prev_limit <= cut <= b.end_ms - min_dur:
                        b.start_ms = cut
                        snapped += 1
                        break
            # Snap end_ms về cut - 2 frame nếu cách cú cắt 1..11 frame
            pos = bisect.bisect_left(sorted_cuts, b.end_ms)
            for ci in (pos - 1, pos):
                if 0 <= ci < len(sorted_cuts):
                    cut = sorted_cuts[ci]
                    dist = abs(cut - b.end_ms)
                    target = cut - two_f
                    if frame_ms * 0.5 <= dist <= eleven_f and b.start_ms + min_dur <= target <= next_limit:
                        b.end_ms = target
                        snapped += 1
                        break

    if snap_2frame:
        for i in range(len(out) - 1):
            a, b = out[i], out[i + 1]
            gap = b.start_ms - a.end_ms
            if 0 <= gap < two_f:
                target = b.start_ms - two_f
                if target - a.start_ms >= min_dur:
                    a.end_ms = target
                    gapped += 1
            elif two_f < gap <= eleven_f:
                target = b.start_ms - two_f
                if snap_shots and sorted_cuts:
                    pos_c = bisect.bisect_right(sorted_cuts, a.end_ms)
                    if pos_c < len(sorted_cuts) and sorted_cuts[pos_c] <= b.start_ms:
                        target = min(target, sorted_cuts[pos_c] - two_f)
                if target > a.end_ms:
                    a.end_ms = target
                    gapped += 1

    return out, snapped, gapped


def cmd_shot_cuts(args: argparse.Namespace) -> int:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH.", file=sys.stderr)
        return 1
    mkv_path = Path(args.mkv).expanduser().resolve()
    if not mkv_path.is_file():
        print(f"Lỗi: Không tìm thấy file video: {mkv_path}", file=sys.stderr)
        return 1

    info = probe_media_info(mkv_path)
    video_stream = next((s for s in (info.get("streams") or []) if s.get("codec_type") == "video"), {})
    fps_val = parse_fps_str(video_stream.get("r_frame_rate") or video_stream.get("avg_frame_rate"))
    vf_parts = []
    if args.fps_sample and args.fps_sample > 0:
        vf_parts.append(f"fps={args.fps_sample}")
    vf_parts.extend(["scale=160:-2", f"select='gt(scene,{args.threshold})'", "showinfo"])
    cmd = [
        ffmpeg_bin, "-nostdin", "-hide_banner", "-an",
        "-i", str(mkv_path),
        "-vf", ",".join(vf_parts),
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    cuts_ms = sorted({
        int(round(float(m) * 1000))
        for m in re.findall(r"pts_time:\s*([0-9.]+)", res.stderr)
    })
    payload = {
        "fps": round(fps_val, 3),
        "frame_ms": round(1000.0 / fps_val, 2),
        "threshold": args.threshold,
        "fps_sample": args.fps_sample,
        "cuts_ms": cuts_ms,
    }
    if args.out:
        out_p = Path(args.out).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Đã lưu: {out_p} ({len(cuts_ms)} cú cắt cảnh, fps={fps_val:.3f})")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_qc(args: argparse.Namespace) -> int:
    vi_path = Path(args.vi_srt).expanduser().resolve()
    if not vi_path.is_file():
        print(f"Lỗi: Không tìm thấy file: {vi_path}", file=sys.stderr)
        return 1
    vi_blocks, _, _ = read_srt(vi_path)
    orig_blocks = read_srt(Path(args.orig).expanduser().resolve())[0] if args.orig else None
    try:
        terms, typos = load_glossary_and_typos(
            Path(args.spec) if args.spec else None,
            Path(args.season_spec) if args.season_spec else None,
            Path(args.ep_spec) if args.ep_spec else None,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Lỗi nạp glossary: {exc}", file=sys.stderr)
        return 1

    flags = run_submqm_qc(vi_blocks, orig_blocks, terms, typos, args.max_cps, args.min_dur_ms)
    counts: dict[str, int] = {}
    for item in flags:
        for iss in item["issues"]:
            counts[iss["type"]] = counts.get(iss["type"], 0) + 1

    payload = {
        "file": vi_path.name,
        "total_blocks": len(vi_blocks),
        "flagged_blocks": len(flags),
        "glossary_terms": len(terms),
        "counts": counts,
        "flags": flags,
    }
    if args.out:
        out_p = Path(args.out).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"SubMQM QC: {vi_path.name} | {len(flags)}/{len(vi_blocks)} block cần xem | glossary={len(terms)} mục")
        if counts:
            print("  Thống kê: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        for item in flags[:20]:
            msg = "; ".join(f"{i['type']}: {i['detail']}" for i in item["issues"])
            print(f"  #{item['block']:04d} [{item['time']}] {item['text']}  -->  {msg}")
        if len(flags) > 20:
            print(f"  ... còn {len(flags) - 20} block nữa (dùng --out hoặc --json để xem hết).")
    return 0


def cmd_memory_update(args: argparse.Namespace) -> int:
    mem_p = Path(args.memory).expanduser().resolve()
    mem: dict = {
        "episode_count": 0,
        "recent_summary": "",
        "last_lines": [],
        "style_samples": {},
        "terms_delta": [],
    }
    if mem_p.is_file():
        try:
            loaded = json.loads(mem_p.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                mem.update(loaded)
        except json.JSONDecodeError as exc:
            print(f"[WARN] Không đọc được {mem_p.name} ({exc}) — tạo lại bộ nhớ mới.", file=sys.stderr)

    mem["episode_count"] = int(mem.get("episode_count", 0)) + 1
    if args.summary:
        mem["recent_summary"] = args.summary.strip()

    if args.terms_added:
        existing_terms = list(mem.get("terms_delta") or [])
        seen = {t.lower() for t in existing_terms}
        is_terms_file = False
        if "," not in args.terms_added and len(args.terms_added) < 250:
            try:
                raw_t = Path(args.terms_added)
                is_terms_file = raw_t.is_file()
            except OSError:
                is_terms_file = False
        new_items = (
            [ln.strip() for ln in Path(args.terms_added).read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
            if is_terms_file
            else [x.strip() for x in args.terms_added.split(",") if x.strip()]
        )
        for item in new_items:
            if item.lower() not in seen:
                seen.add(item.lower())
                existing_terms.append(item)
        mem["terms_delta"] = existing_terms[-40:]

    if args.vi_srt:
        vi_blocks, _, _ = read_srt(Path(args.vi_srt).expanduser().resolve())
        mem["last_lines"] = [
            {"index": b.index, "text": re.sub(r"\s*\n\s*", " / ", strip_tags(b.text)).strip()}
            for b in vi_blocks[-5:]
        ]
        if args.dialogue_map:
            dmap = load_dialogue_map(Path(args.dialogue_map))
            orig_blocks = read_srt(Path(args.orig).expanduser().resolve())[0] if args.orig else None
            samples: dict[str, list[str]] = dict(mem.get("style_samples") or {})
            for b in vi_blocks:
                idxs = _map_vi_block_to_orig_indices(b, orig_blocks)
                entry = next((dmap["lines"][i] for i in idxs if i in dmap["lines"]), None)
                if not entry or not entry.get("from"):
                    continue
                speaker = str(entry["from"]).upper()
                flat = re.sub(r"\s*\n\s*", " ", strip_tags(b.text)).strip()
                if 12 <= len(flat) <= 65 and not is_multi_speaker(b.text):
                    cur = list(samples.get(speaker) or [])
                    if flat not in cur:
                        cur.append(flat)
                        samples[speaker] = cur[-args.max_samples:]
            mem["style_samples"] = samples

    mem_p.parent.mkdir(parents=True, exist_ok=True)
    mem_p.write_text(json.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã cập nhật discourse memory: {mem_p} (tập thứ {mem['episode_count']}, {len(mem.get('style_samples') or {})} nhân vật)")
    return 0


def cmd_sync_check(args: argparse.Namespace) -> int:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("Lỗi: Chưa tìm thấy `ffmpeg` trong PATH.", file=sys.stderr)
        return 1
    mkv_path = Path(args.mkv).expanduser().resolve()
    srt_path = Path(args.srt).expanduser().resolve()
    if not mkv_path.is_file() or not srt_path.is_file():
        print("Lỗi: Không tìm thấy file video hoặc phụ đề.", file=sys.stderr)
        return 1

    if args.step_ms <= 0 or args.max_offset < 0 or args.window_sec <= 0 or args.samples < 1:
        print(
            "Lỗi: yêu cầu --step-ms > 0, --max-offset >= 0, --window-sec > 0, --samples >= 1.",
            file=sys.stderr,
        )
        return 1
    blocks, _, _ = read_srt(srt_path)
    clean, _, _, _ = clean_blocks(blocks)
    if not clean:
        print("Lỗi: File .srt không có block thoại hợp lệ.", file=sys.stderr)
        return 1

    dur_ms, ref_start_ms, _ = probe_stream_sync_offsets(mkv_path)
    win_ms = max(10_000, int(args.window_sec * 1000))
    span_start = clean[0].start_ms
    span_end = clean[-1].end_ms
    if dur_ms is not None and span_end > dur_ms + 1000:
        print(
            f"[WARN] Phụ đề kéo dài quá video: last={fmt_ms(span_end)} > video={fmt_ms(dur_ms)} "
            f"(nghi sai FPS hoặc sai bản release!)."
        )
    if ref_start_ms is not None and abs(ref_start_ms) > 20:
        print(f"[INFO] Stream gốc có start_time={ref_start_ms:+d}ms.")

    if span_end - span_start <= win_ms:
        windows = [(max(0, span_start - args.max_offset), span_end + args.max_offset)]
    else:
        n = max(1, args.samples)
        usable = span_end - span_start - win_ms
        windows = []
        for i in range(n):
            frac = 0.0 if n == 1 else i / (n - 1)
            ws = span_start + int(round(usable * frac))
            we = ws + win_ms
            if dur_ms is not None:
                we = min(dur_ms, we)
            if we > ws + 5000:
                windows.append((ws, we))

    method = getattr(args, "method", "onset")
    workers = max(1, min(args.workers, len(windows)))
    offsets = list(range(-args.max_offset, args.max_offset + 1, args.step_ms))
    if 0 not in offsets:
        offsets.append(0)
        offsets.sort()

    win_onsets: list[tuple[int, int, list[float]]] = []
    if method == "onset":
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                (ws, we, pool.submit(extract_pcm_window, ffmpeg_bin, mkv_path, ws, we, 8000))
                for ws, we in windows
            ]
            for ws, we, fut in futs:
                env = compute_onset_envelope(fut.result(), sample_rate=8000, frame_ms=20)
                if env:
                    win_onsets.append((ws, we, env))
        if not win_onsets:
            method = "silence"

    if method == "onset":
        def pooled_score(subset, off: int) -> float:
            s_sum = 0.0
            c_sum = 0
            for ws, we, env in subset:
                sc, cnt = score_onset_offset(clean, env, off, ws, we)
                s_sum += sc * cnt
                c_sum += cnt
            return (s_sum / c_sum) if c_sum else 0.0

        zero_score = pooled_score(win_onsets, 0)
        scored = [(off, pooled_score(win_onsets, off)) for off in offsets]
        best_off, best_score = max(scored, key=lambda item: (item[1], -abs(item[0])))

        per_win = []
        for ws, we, env in win_onsets:
            z_sc, cnt = score_onset_offset(clean, env, 0, ws, we)
            b_off, b_sc = max(
                ((off, score_onset_offset(clean, env, off, ws, we)[0]) for off in offsets),
                key=lambda item: (item[1], -abs(item[0])),
            )
            per_win.append({
                "window": f"{fmt_ms(ws)}-->{fmt_ms(we)}",
                "zero_score": round(z_sc, 4),
                "best_offset_ms": b_off,
                "best_score": round(b_sc, 4),
                "sub_cues": cnt,
            })

        half = max(1, len(win_onsets) // 2)
        early_set, late_set = win_onsets[:half], win_onsets[-half:]
        early_off, early_sc = max(((off, pooled_score(early_set, off)) for off in offsets), key=lambda item: (item[1], -abs(item[0])))
        late_off, late_sc = max(((off, pooled_score(late_set, off)) for off in offsets), key=lambda item: (item[1], -abs(item[0])))
        drift_ms = late_off - early_off
        gain = best_score - zero_score
        rel_gain = (gain / max(1e-6, best_score)) if best_score > 0 else 0.0
        early_rel = (early_sc - pooled_score(early_set, 0)) / max(1e-6, early_sc) if early_sc > 0 else 0.0
        late_rel = (late_sc - pooled_score(late_set, 0)) / max(1e-6, late_sc) if late_sc > 0 else 0.0

        verdict = "OK"
        if dur_ms is not None and span_end > dur_ms + 1500:
            verdict = "LENGTH_MISMATCH"
        elif (
            len(win_onsets) >= 4
            and abs(drift_ms) >= 700
            and max(early_rel, late_rel) >= 0.15
            and abs(early_off - late_off) > abs(best_off) * 0.5
            and (early_sc + late_sc) / 2.0 > best_score * 1.12
        ):
            verdict = "DRIFTING"
        elif abs(best_off) >= 300 and rel_gain >= 0.18:
            verdict = "SHIFTED"

        if args.json:
            print(json.dumps({
                "method": "onset",
                "verdict": verdict,
                "video_duration_ms": dur_ms,
                "srt_last_end_ms": span_end,
                "zero_score": round(zero_score, 4),
                "best_offset_ms": best_off,
                "best_score": round(best_score, 4),
                "rel_gain": round(rel_gain, 3),
                "early_offset_ms": early_off,
                "late_offset_ms": late_off,
                "drift_ms": drift_ms,
                "windows": per_win,
            }, ensure_ascii=False, indent=2))
        else:
            print(f"Sync-check [onset 300-3400Hz]: {srt_path.name} vs {mkv_path.name}")
            if dur_ms is not None:
                print(f"  Thời lượng: SRT cuối={fmt_ms(span_end)} | Video={fmt_ms(dur_ms)}")
            print(
                f"  Điểm onset @0ms: {zero_score:.3f} | "
                f"Tốt nhất: {best_off:+d}ms ({best_score:.3f}, Δrel={rel_gain * 100:+.1f}%)"
            )
            print(f"  Đầu vs cuối phim: đầu={early_off:+d}ms | cuối={late_off:+d}ms (trôi={drift_ms:+d}ms)")
            for w in per_win:
                print(
                    f"    {w['window']} :: @0ms={w['zero_score']:.3f} | "
                    f"best={w['best_offset_ms']:+d}ms ({w['best_score']:.3f}, n={w['sub_cues']})"
                )
            if verdict == "OK":
                print("  [PASS] Mốc bắt đầu phụ đề khớp khởi phát giọng nói video.")
            elif verdict == "SHIFTED":
                print(f"  [FAIL] Nghi lệch hằng số {best_off:+d}ms! Thử: srt_tool.py shift \"{srt_path}\" --offset-ms {best_off}")
            elif verdict == "DRIFTING":
                print(f"  [FAIL] Nghi trôi tuyến tính (đầu {early_off:+d}ms -> cuối {late_off:+d}ms, Δ={drift_ms:+d}ms)!")
            else:
                print("  [FAIL] Phụ đề dài vượt quá video — nghi sai bản release hoặc sai FPS!")
        return 0 if verdict == "OK" else 1

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            (ws, we, pool.submit(detect_silences, ffmpeg_bin, mkv_path, ws, we, args.noise, args.min_dur))
            for ws, we in windows
        ]
        win_speech = [(ws, we, invert_silences_to_speech(ws, we, fut.result())) for ws, we, fut in futs]

    def pooled_score(subset: list[tuple[int, int, list[tuple[int, int]]]], off: int) -> float:
        hit_sum = 0.0
        w_sum = 0
        for ws, we, sp in subset:
            sc, sub_ms = score_offset(clean, sp, off, ws, we)
            hit_sum += sc * sub_ms
            w_sum += sub_ms
        return (hit_sum / w_sum) if w_sum else 0.0

    zero_score = pooled_score(win_speech, 0)
    scored = [(off, pooled_score(win_speech, off)) for off in offsets]
    best_off, best_score = max(scored, key=lambda item: (item[1], -abs(item[0])))

    per_win: list[dict] = []
    for ws, we, sp in win_speech:
        z_sc, sub_ms = score_offset(clean, sp, 0, ws, we)
        b_off, b_sc = max(
            ((off, score_offset(clean, sp, off, ws, we)[0]) for off in offsets),
            key=lambda item: (item[1], -abs(item[0])),
        )
        per_win.append({
            "window": f"{fmt_ms(ws)}-->{fmt_ms(we)}",
            "zero_score": round(z_sc, 3),
            "best_offset_ms": b_off,
            "best_score": round(b_sc, 3),
            "sub_ms": sub_ms,
        })

    half = max(1, len(win_speech) // 2)
    early_set = win_speech[:half]
    late_set = win_speech[-half:]
    early_off, early_sc = max(
        ((off, pooled_score(early_set, off)) for off in offsets),
        key=lambda item: (item[1], -abs(item[0])),
    )
    late_off, late_sc = max(
        ((off, pooled_score(late_set, off)) for off in offsets),
        key=lambda item: (item[1], -abs(item[0])),
    )
    early_gain = early_sc - pooled_score(early_set, 0)
    late_gain = late_sc - pooled_score(late_set, 0)
    drift_ms = late_off - early_off
    gain = best_score - zero_score

    verdict = "OK"
    if dur_ms is not None and span_end > dur_ms + 1500:
        verdict = "LENGTH_MISMATCH"
    elif (
        len(win_speech) >= 4
        and abs(drift_ms) >= 700
        and max(early_gain, late_gain) >= 0.04
        and abs(early_off - late_off) > abs(best_off) * 0.5
        and (early_sc + late_sc) / 2.0 > best_score + 0.03
    ):
        verdict = "DRIFTING"
    elif abs(best_off) >= 300 and gain >= 0.04:
        verdict = "SHIFTED"

    if args.json:
        print(json.dumps({
            "verdict": verdict,
            "video_duration_ms": dur_ms,
            "srt_last_end_ms": span_end,
            "zero_score": round(zero_score, 3),
            "best_offset_ms": best_off,
            "best_score": round(best_score, 3),
            "gain": round(gain, 3),
            "early_offset_ms": early_off,
            "late_offset_ms": late_off,
            "drift_ms": drift_ms,
            "windows": per_win,
        }, ensure_ascii=False, indent=2))
    else:
        print(f"Sync-check: {srt_path.name} vs {mkv_path.name}")
        if dur_ms is not None:
            print(f"  Thời lượng: SRT cuối={fmt_ms(span_end)} | Video={fmt_ms(dur_ms)}")
        print(
            f"  Điểm khớp tiếng @0ms: {zero_score * 100:.1f}% | "
            f"Tốt nhất: {best_off:+d}ms ({best_score * 100:.1f}%, Δ={gain * 100:+.1f}%)"
        )
        print(f"  Đầu vs cuối phim: đầu={early_off:+d}ms | cuối={late_off:+d}ms (trôi={drift_ms:+d}ms)")
        for w in per_win:
            print(
                f"    {w['window']} :: @0ms={w['zero_score'] * 100:.1f}% | "
                f"best={w['best_offset_ms']:+d}ms ({w['best_score'] * 100:.1f}%)"
            )
        if verdict == "OK":
            print("  [PASS] Phụ đề khớp nhịp âm thanh video.")
        elif verdict == "SHIFTED":
            print(
                f"  [FAIL] Nghi lệch hằng số {best_off:+d}ms! "
                f"Thử: srt_tool.py shift \"{srt_path}\" --offset-ms {best_off}"
            )
        elif verdict == "DRIFTING":
            print(
                f"  [FAIL] Nghi trôi tuyến tính (đầu {early_off:+d}ms -> cuối {late_off:+d}ms, Δ={drift_ms:+d}ms) "
                f"— kiểm tra FPS (VD: 25 <-> 23.976) hoặc bản release khác!"
            )
        else:
            print("  [FAIL] Phụ đề dài vượt quá video — nghi sai bản release hoặc sai FPS!")

    return 0 if verdict == "OK" else 1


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

    orig_blocks_cache: list[SrtBlock] | None = None
    sync_summary = ""
    if args.orig:
        orig_blocks_cache, _, _ = read_srt(Path(args.orig).expanduser().resolve())
        orig_clean, _, _, _ = clean_blocks(orig_blocks_cache)
        if orig_clean:
            al = analyze_alignment(blocks, orig_clean)
            sync_summary = (
                f" | sync: start={al['start_exact']}/{len(blocks)} "
                f"cov={al['en_coverage_pct']:.1f}% med={al['median_diff_ms']:+d}ms "
                f"drift={al['drift_ms']:+d}ms"
            )
            if blocks[0].start_ms != orig_clean[0].start_ms:
                warnings.append(
                    f"Mốc đầu khác file gốc sau lọc: VI={fmt_ms(blocks[0].start_ms)} vs EN={fmt_ms(orig_clean[0].start_ms)}"
                )
            if blocks[-1].end_ms != orig_clean[-1].end_ms:
                warnings.append(
                    f"Mốc cuối khác file gốc sau lọc: VI={fmt_ms(blocks[-1].end_ms)} vs EN={fmt_ms(orig_clean[-1].end_ms)}"
                )
            if al["unmatched_en"]:
                msg = (
                    f"Có {len(al['unmatched_en'])} block gốc không có sub Việt chồng thời gian "
                    f"(nghi sót/lệch block): {al['unmatched_en'][:15]}"
                )
                (errors if args.strict_sync else warnings).append(msg)
            if al["orphan_vi"]:
                msg = (
                    f"Có {len(al['orphan_vi'])} block Việt không trùng thời gian với block gốc nào "
                    f"(nghi lệch timeline): {al['orphan_vi'][:15]}"
                )
                (errors if args.strict_sync else warnings).append(msg)
            if abs(al["median_diff_ms"]) >= 150:
                msg = f"Độ lệch trung vị so với file gốc lớn ({al['median_diff_ms']:+d}ms) — nghi lệch toàn file!"
                (errors if args.strict_sync else warnings).append(msg)
            if len(blocks) >= 20 and abs(al["drift_ms"]) >= 300:
                msg = (
                    f"Nghi trôi dần timeline: quý đầu={al['first_q_diff_ms']:+d}ms "
                    f"-> quý cuối={al['last_q_diff_ms']:+d}ms (Δ={al['drift_ms']:+d}ms)!"
                )
                (errors if args.strict_sync else warnings).append(msg)
            gap_hits = find_translation_gaps(blocks, orig_clean)
            ms_drops = [f"#{vi_i}: {det}" for vi_i, _oi, gt, det in gap_hits if gt == "MISSING_SPEAKER_LINE"]
            under_hits = [f"#{vi_i}: {det}" for vi_i, _oi, gt, det in gap_hits if gt == "UNDER_TRANSLATED"]
            copy_hits = [f"#{vi_i}: {det}" for vi_i, _oi, gt, det in gap_hits if gt == "UNTRANSLATED_COPY"]
            if ms_drops:
                msg = f"Nghi bỏ sót lượt người nói thứ 2 ({len(ms_drops)}): " + "; ".join(ms_drops[:6])
                (errors if args.strict_sync else warnings).append(msg)
            if under_hits:
                warnings.append(f"Nghi dịch hụt ({len(under_hits)}): " + "; ".join(under_hits[:6]))
            if copy_hits:
                warnings.append(f"Nghi chép nguyên câu tiếng Anh ({len(copy_hits)}): " + "; ".join(copy_hits[:6]))

    long_dur = [b.index for b in blocks if (b.end_ms - b.start_ms) > 9000]
    if long_dur:
        warnings.append(f"Block dài > 9s (nghi ghép qua cảnh nghỉ): {long_dur[:10]}")

    if args.mkv:
        mkv_path = Path(args.mkv).expanduser().resolve()
        if not mkv_path.is_file():
            errors.append(f"Không tìm thấy file --mkv: {mkv_path}")
        else:
            dur_ms, ref_start, _ = probe_stream_sync_offsets(mkv_path)
            if dur_ms is not None:
                if blocks[-1].end_ms > dur_ms + 2000:
                    errors.append(
                        f"Sub cuối vượt quá độ dài video: VI={fmt_ms(blocks[-1].end_ms)} > MKV={fmt_ms(dur_ms)}"
                    )
                elif blocks[-1].end_ms > dur_ms + 500:
                    warnings.append(
                        f"Sub cuối nhỉnh hơn độ dài video: VI={fmt_ms(blocks[-1].end_ms)} vs MKV={fmt_ms(dur_ms)}"
                    )
            if ref_start is not None and abs(ref_start) > 20:
                warnings.append(f"Stream A/V trong MKV có start_time={ref_start:+d}ms.")

    pronoun_summary = ""
    pronouns_path = getattr(args, "pronouns", None)
    if pronouns_path:
        spec_p = getattr(args, "spec", None)
        season_p = getattr(args, "season_spec", None)
        ep_p = getattr(args, "ep_spec", None)
        if not (spec_p or season_p or ep_p):
            errors.append("Khi truyền --pronouns cần ít nhất một file --spec / --season-spec / --ep-spec.")
        else:
            try:
                dmap = load_dialogue_map(Path(pronouns_path))
                matrix = load_pronoun_matrix(
                    Path(spec_p) if spec_p else None,
                    Path(season_p) if season_p else None,
                    Path(ep_p) if ep_p else None,
                )
                p_stats: dict = {}
                forbid_hits, p_warns, checked_turns = check_pronouns(
                    blocks, dmap, matrix, orig_blocks_cache, stats=p_stats
                )
                strict_issues = p_stats.get("strict_issues") or []
                pronoun_summary = (
                    f" | pronouns: {p_stats.get('mapped_blocks', 0)}/{len(blocks)} map, "
                    f"{checked_turns} lượt, {len(forbid_hits)} cấm, {len(strict_issues)} khóa"
                )
                strict_p = getattr(args, "strict_pronouns", False)
                for h in forbid_hits:
                    (errors if strict_p else warnings).append(h)
                if strict_p:
                    strict_set = set(strict_issues)
                    for si in strict_issues:
                        errors.append(si)
                    warnings.extend(w for w in p_warns if w not in strict_set)
                else:
                    warnings.extend(p_warns)
            except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"Lỗi kiểm tra xưng hô (--pronouns): {exc}")

    print(f"Audit: {vi_path.name} | {len(blocks)} block | 1..{len(blocks)} | size={vi_path.stat().st_size} B{sync_summary}{pronoun_summary}")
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
    pbd.add_argument("--no-scene-boundary", dest="prefer_scene_boundary", action="store_false", help="Không ưu tiên cắt batch tại ranh giới cảnh")
    pbd.set_defaults(prefer_scene_boundary=True)
    pbd.add_argument("--context", type=int, default=0, help="Số block cuối batch trước in dạng [CTX] gối đầu (mặc định: 0)")
    pbd.add_argument("--dialogue-map", help="File dialogue_map.json để gắn nhãn cảnh & Speaker→Listener vào từng dòng")
    pbd.add_argument("--spec", help="File đặc tả show.spec.md có khối ```pronoun-matrix")
    pbd.add_argument("--season-spec", help="File đặc tả season.spec.md (ghi đè show)")
    pbd.add_argument("--ep-spec", help="File đặc tả E<YY>.spec.md (ghi đè season & show)")
    pbd.add_argument("--memory", help="File memory.json (Rolling Discourse Memory / TTA)")
    pbd.add_argument("--strict-map", action="store_true", help="Chặn xuất batch nếu còn block chưa gán người nói, confidence low/pending hoặc thiếu change_reason")
    pbd.set_defaults(func=cmd_batch_dump)

    pidm = sub.add_parser("init-dialogue-map", help="Tạo khung dialogue_map.json đủ 100%% block thoại kèm cảnh & gợi ý tên.")
    pidm.add_argument("srt")
    pidm.add_argument("--frames-map", help="File frames_map.json từ extract_frames.py")
    pidm.add_argument("--spec", help="File show.spec.md có khối ```pronoun-matrix")
    pidm.add_argument("--season-spec", help="File season.spec.md")
    pidm.add_argument("--ep-spec", help="File E<YY>.spec.md")
    pidm.add_argument("--scene-gap", type=int, default=2000, help="Ngưỡng khoảng nghỉ (ms) tách cảnh nếu thiếu --frames-map")
    pidm.add_argument("--out", help="Đường dẫn lưu dialogue_map.json")
    pidm.set_defaults(func=cmd_init_dialogue_map)

    pw = sub.add_parser("wrap", help="Gộp câu ngắn về 1 dòng và cân lại dòng > max-line (mặc định 42).")
    pw.add_argument("srt")
    pw.add_argument("--max-line", type=int, default=42)
    pw.add_argument("--spec", help="File đặc tả specs/<phim>.spec.md để nạp cụm từ bảo vệ ngắt dòng")
    pw.add_argument("--terms", help="File text/JSON liệt kê cụm từ bảo vệ ngắt dòng")
    pw.add_argument("--compound-dict", help="File text/JSON bổ sung từ ghép tiếng Việt bảo vệ ngắt dòng")
    pw.add_argument("--in-place", action="store_true")
    pw.add_argument("--out")
    pw.set_defaults(func=cmd_wrap)

    px = sub.add_parser("extract-srt", help="Tách track phụ đề tiếng Anh thường (chỉ dùng SDH khi bật --fallback-sdh).")
    px.add_argument("mkv")
    px.add_argument("--out", help="Đường dẫn file .srt đầu ra (mặc định: <tên_mkv>.eng.srt)")
    px.add_argument("--list", action="store_true", help="Chỉ liệt kê các track phụ đề trong file .mkv")
    px.add_argument("--fallback-sdh", action="store_true", help="Nếu không có eng thường, tự gọi sdh_to_eng.py làm sạch SDH -> .eng.srt")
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
    pb.add_argument("--compound-dict", help="File text/JSON bổ sung từ ghép tiếng Việt bảo vệ ngắt dòng")
    pb.add_argument("--gap-ms", type=int, default=100, help="Khe hở mặc định (ms) khi split/rebalance (mặc định: 100)")
    pb.add_argument("--noise", type=int, default=-28, help="Ngưỡng dB cho silencedetect khi truyền --mkv")
    pb.add_argument("--min-dur", type=float, default=0.10, help="Độ dài tối thiểu khoảng lặng (giây)")
    pb.add_argument("--allow-time-overflow", action="store_true", help="Cho phép explicit 'times' nới vượt biên block gốc")
    pb.add_argument("--allow-empty", action="store_true", help="Cho phép bỏ qua block thoại có giá trị rỗng/null trong JSON")
    pb.add_argument("--shots", help="File shot_cuts.json từ lệnh shot-cuts")
    pb.add_argument("--snap-shots", action="store_true", help="Snap biên cue cách cú cắt 1–11 frame chuẩn Netflix")
    pb.add_argument("--snap-2frame", action="store_true", help="Khép khe micro-gap về tối thiểu 2 frame chuẩn Netflix")
    pb.set_defaults(func=cmd_build)

    pshot = sub.add_parser("shot-cuts", help="Phát hiện cú cắt cảnh thật trong .mkv để snap timing hoặc phân cảnh.")
    pshot.add_argument("mkv")
    pshot.add_argument("--threshold", type=float, default=0.35, help="Ngưỡng thay đổi cảnh (mặc định: 0.35)")
    pshot.add_argument("--fps-sample", type=float, default=6.0, help="Tốc độ lấy mẫu fps khi quét (0 = toàn bộ frame; mặc định: 6)")
    pshot.add_argument("--out", help="Đường dẫn lưu shot_cuts.json")
    pshot.set_defaults(func=cmd_shot_cuts)

    pqc = sub.add_parser("qc", help="Quét SubMQM tự động (glossary, typo gốc, calque, CPS, câu quá ngắn, sót EN).")
    pqc.add_argument("vi_srt")
    pqc.add_argument("--orig", help="File .eng.srt gốc để đối chiếu thuật ngữ glossary")
    pqc.add_argument("--spec", help="File show.spec.md")
    pqc.add_argument("--season-spec", help="File season.spec.md")
    pqc.add_argument("--ep-spec", help="File E<YY>.spec.md")
    pqc.add_argument("--max-cps", type=float, default=22.0, help="Ngưỡng tốc độ đọc ký tự/giây (mặc định: 22)")
    pqc.add_argument("--min-dur-ms", type=int, default=833, help="Thời lượng tối thiểu ms (mặc định: 833 ~ 20 frame)")
    pqc.add_argument("--out", help="Lưu danh sách cờ ra qc_flags.json")
    pqc.add_argument("--json", action="store_true", help="Xuất JSON ra stdout")
    pqc.set_defaults(func=cmd_qc)

    pmem = sub.add_parser("memory-update", help="Cập nhật Rolling Discourse Memory (TTA) sau mỗi tập.")
    pmem.add_argument("memory", help="Đường dẫn memory.json")
    pmem.add_argument("--summary", help="Tóm tắt 2–3 câu nối tập sau")
    pmem.add_argument("--vi-srt", help="File .vi.srt vừa dịch xong để lấy 5 dòng cuối & câu mẫu nhân vật")
    pmem.add_argument("--orig", help="File .eng.srt gốc (dùng cùng --dialogue-map)")
    pmem.add_argument("--dialogue-map", help="File dialogue_map.json để trích câu mẫu theo từng nhân vật")
    pmem.add_argument("--terms-added", help="Danh sách thuật ngữ mới (chuỗi phẩy hoặc đường dẫn file)")
    pmem.add_argument("--max-samples", type=int, default=3, help="Số câu mẫu tối đa mỗi nhân vật (mặc định: 3)")
    pmem.set_defaults(func=cmd_memory_update)

    psh = sub.add_parser("shift", help="Dịch mốc thời gian hoặc đổi hệ số FPS cho file .srt.")
    psh.add_argument("srt")
    psh.add_argument("--offset-ms", type=int, default=0, help="Cộng/trừ hằng số ms (VD: -1500 hoặc 2500)")
    psh.add_argument("--scale", type=float, default=1.0, help="Nhân hệ số co giãn thời gian (mặc định: 1.0)")
    psh.add_argument("--from-fps", type=float, help="FPS nguồn (VD: 25) để quy đổi sang --to-fps")
    psh.add_argument("--to-fps", type=float, help="FPS đích của video (VD: 23.976)")
    psh.add_argument("--in-place", action="store_true")
    psh.add_argument("--out")
    psh.set_defaults(func=cmd_shift)

    psc = sub.add_parser("sync-check", help="Kiểm tra nhanh phụ đề .srt có bị lệch hay trôi so với audio trong .mkv.")
    psc.add_argument("mkv")
    psc.add_argument("srt")
    psc.add_argument("--samples", type=int, default=8, help="Số cửa sổ lấy mẫu rải đều (mặc định: 8)")
    psc.add_argument("--window-sec", type=int, default=45, help="Độ dài mỗi cửa sổ giây (mặc định: 45)")
    psc.add_argument("--max-offset", type=int, default=3000, help="Biên quét độ lệch ±ms (mặc định: 3000)")
    psc.add_argument("--step-ms", type=int, default=100, help="Bước quét độ lệch ms (mặc định: 100)")
    psc.add_argument("--noise", type=int, default=-28, help="Ngưỡng dB cho silencedetect (mặc định: -28)")
    psc.add_argument("--min-dur", type=float, default=0.10, help="Độ dài tối thiểu khoảng lặng giây (mặc định: 0.10)")
    psc.add_argument("--workers", type=int, default=default_workers, help=f"Số ffmpeg song song (mặc định: {default_workers})")
    psc.add_argument("--method", choices=("onset", "silence"), default="onset", help="Thuật toán đo lệch: onset (mặc định, lọc 300-3400Hz) hoặc silence")
    psc.add_argument("--json", action="store_true", help="Xuất kết quả dạng JSON")
    psc.set_defaults(func=cmd_sync_check)

    pa = sub.add_parser("audit", help="Kiểm tra bắt buộc file .vi.srt đầu ra.")
    pa.add_argument("vi_srt")
    pa.add_argument("--max-line", type=int, default=42)
    pa.add_argument("--orig", help="File .srt gốc để đối chiếu đồng bộ toàn tập")
    pa.add_argument("--mkv", help="File .mkv để kiểm tra tổng độ dài & start_time stream")
    pa.add_argument("--strict-sync", action="store_true", help="Đổi các cảnh báo lệch đồng bộ thành [FAIL]")
    pa.add_argument("--pronouns", help="File dialogue_map.json để kiểm tra xưng hô theo cặp có hướng")
    pa.add_argument("--spec", help="File đặc tả show.spec.md có khối ```pronoun-matrix")
    pa.add_argument("--season-spec", help="File đặc tả season.spec.md (ghi đè show)")
    pa.add_argument("--ep-spec", help="File đặc tả E<YY>.spec.md (ghi đè season & show)")
    pa.add_argument("--strict-pronouns", action="store_true", help="Khóa cứng: chuyển lỗi forbid/unexpected/drift/thiếu change_reason/thiếu map/sai cast/confidence thấp thành [FAIL]")
    pa.set_defaults(func=cmd_audit)

    return p


def main() -> int:
    configure_utf8_console()
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
