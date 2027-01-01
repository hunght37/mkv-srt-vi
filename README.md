<div align="center">

# `mkv-srt-vi`

**Dịch phụ đề `.srt` Anh → Việt tự nhiên dựa trên ngữ cảnh hình ảnh trích xuất trực tiếp từ `.mkv`.**

Không Whisper · Không phiên âm audio · Không `pip install` · Tuyệt đối từ chối SDH

[![Release](https://img.shields.io/github/v/release/hunght37/mkv-srt-vi?style=flat-square&color=2ea043)](https://github.com/hunght37/mkv-srt-vi/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#yêu-cầu)
[![Dependencies](https://img.shields.io/badge/deps-stdlib%20%2B%20ffmpeg-0f766e?style=flat-square)](#yêu-cầu)
[![Tests](https://img.shields.io/badge/tests-69%20unittest-2563eb?style=flat-square)](#kiểm-thử)

[Tính năng](#tính-năng-nổi-bật) · [Quy trình](#quy-trình-hoạt-động) · [Cài đặt](#cài-đặt) · [Sử dụng nhanh](#sử-dụng-nhanh) · [Tài liệu CLI](./references/cli.md)

</div>

---

## Vì sao cần `mkv-srt-vi`?

Dịch phụ đề thuần văn bản thường nhầm **người nói, giới tính, tuổi tác và vai vế** — dẫn đến xưng hô gượng gạo hoặc nhảy đại từ giữa chừng. `mkv-srt-vi` lấy khung hình thật từ file `.mkv` để khóa cứng bảng xưng hô theo từng bộ phim, đồng thời tự động chuẩn hóa phụ đề chuẩn phát sóng (gộp câu cắt vụn, tách câu quá dài, lọc nhạc/credit và giới hạn `≤ 42` ký tự/dòng).

## Tính năng nổi bật

| Tính năng | Mô tả |
| --- | --- |
| **Tách phụ đề an toàn (+ dự phòng SDH)** | `extract-srt` mặc định chỉ chọn track tiếng Anh thường dạng text (`eng`), từ chối `SDH`/`HI`/`CC`/`forced`/PGS. Nếu `.mkv` **chỉ có SDH và không có `eng` thường**, có phương án dự phòng **`--fallback-sdh`** hoặc **`scripts/sdh_to_eng.py`** để tự lọc `[...]`, `(...)`, nhãn người nói `NAME:`, nhạc `♪`, credit thành `.eng.srt` sạch và dọn `.sdh.srt` tạm. |
| **Chống lệch & trôi phụ đề** | `sync-check` mặc định dùng **`--method onset`** (lọc dải giọng `300–3400 Hz`, khởi phát `log-RMS` 2-frame `40ms` + cửa sổ dung sai tam giác `±120ms`, giữ nguyên `--method silence` dùng **Youden's J** để đối chiếu). `shift` dịch `ms` hoặc đổi FPS. `build` chặn nhảy cóc block thoại, chặn `times` vượt biên, dò `silencedetect` song song và kiểm tra chồng lấn sau `snap-shots`. |
| **Trích ảnh thông minh & nhận diện người nói** | Chạy `ffmpeg` song song (`--workers`), ghép lưới **`--grid 4x4`**, chụp **giữa block (`--sample-ratio 0.35`)**, **`--focus-pronouns`** tự bắt buộc chụp **turn thứ 2 của mỗi cảnh mới (reverse-shot lộ mặt người nghe B)**, block 2 người / danh xưng / gọi tên (**`vocative_cue`**) / thoại `<i>`, gom **`scenes`** vào `frames_map.json`, **`--verify-scenes`** (exact-seek `480px` cho 2 câu mở cảnh + mọi block rủi ro), tùy chọn **`--shots shot_cuts.json`**. |
| **Đặc tả 3 lớp & Khóa cứng `pronoun-matrix`** | Tách biệt hoàn toàn xưng hô theo cặp có hướng `from → to` và `mode` cảnh qua `specs/<TênPhim>/show.spec.md` → `S<XX>/season.spec.md` → `S<XX>/E<YY>.spec.md`. **Khóa cứng mặc định (`locked: true`):** cấm đổi `self`/`addr` giữa cảnh/tập nếu thiếu **`change_reason`** (+ `trigger_block`). Hỗ trợ neo hình ảnh `appearance`, `aliases`, `disguises` (cải trang/tóc giả) và ```` ```glossary ````. |
| **Ngắt dòng Knuth–Plass DP & Discourse Memory** | `wrap` / `build` tối ưu ngắt 2 dòng kiểu **Knuth–Plass DP** (tránh cắt gãy từ ghép tiếng Việt & thuật ngữ spec, chống rớt hư từ cuối dòng 1, ưu tiên kim tự tháp ngược). `memory-update` + `batch-dump --memory` duy trì tóm tắt, 5 câu cuối, câu mẫu giọng từng nhân vật và thuật ngữ mới xuyên suốt các tập. |
| **Dịch 2 lượt, `init-dialogue-map` & SubMQM `qc`** | `init-dialogue-map` dựng khung `dialogue_map.json` đủ **`100%`** block thoại kèm `risks` & gợi ý `name_hits` (`confidence: "pending"`). `batch-dump --strict-map` chặn dịch khi còn block chưa khóa, in **`# Character visual anchors:`**, **`# Active pronoun rules (LOCKED):`**, `[CTX]` và nhãn `<Sxx mode \| A→B>`. Lượt **6C `qc`** quét `HIGH_CPS`, `TOO_SHORT < 833ms`, `GLOSSARY_MISS`, `TYPO_SOURCE`, `CALQUE_STYLE`, `ASCII_LEAK`. |
| **Kiểm soát chất lượng chặt chẽ** | `audit --orig --mkv --pronouns --strict-pronouns` kiểm tra đồng bộ **toàn tập** (độ phủ, block sót/mồ côi, lệch trung vị, độ trôi quý đầu → cuối, độ dài `.mkv`), **khóa cứng xưng hô toàn diện** (`forbid`, **allow-list đại từ ngôi 1/2** bỏ qua ngôi 3 / từ ghép / trích dẫn / `<chức danh> <Tên người khác>`, **trôi xuyên cảnh toàn tập**, `change_reason`, độ phủ `dialogue_map` `100%`, nhân vật lạ, lệch `present` cảnh, `confidence: low/pending`), liên tục `1..N`, chồng lấn, thẻ `<i>`, sót `♪`/credit, `> 2` dòng, `> 42` ký tự. |
| **Dọn dẹp & mux MKV sạch (bắt buộc mặc định)** | Sau mỗi tập/phim đạt `audit`, `mux_vi_and_cleanup.py` tự xóa `.eng.srt` đã tách, gỡ track `SDH`/`HI`/`CC` có sẵn trong `.mkv`, giữ sub Anh thường (tắt mặc định) và mux `.vi.srt` (`vie`, mặc định) sang `<src-dir>/mux` bằng `mkvmerge`. |
| **Không phụ thuộc thư viện ngoài** | Toàn bộ mã nguồn và `69` unit/integration test chỉ dùng **Python stdlib** + `ffmpeg` / `ffprobe` *(tùy chọn `mkvmerge` cho bước mux cuối)*. |

## Quy trình hoạt động

```mermaid
flowchart LR
    A["1. Spec 3 lớp + pronoun-matrix<br/>show / season / E[YY]"] --> B["2. Tra cast: tuổi, vai vế<br/>& quan hệ nhân vật"]
    B --> C["3. extract-srt + sync-check<br/>+ --smart --focus-pronouns"]
    C --> D["4. --verify-scenes (exact 480px)<br/>xem qua frames_map.json"]
    D --> E["5. Lượt 6A: init-dialogue-map<br/>& khóa A→B, present, confidence"]
    E --> F["6. Lượt 6B: batch-dump --strict-map<br/>≤ 100 + anchors + [CTX] + memory"]
    F --> G["7. build (Knuth–Plass DP) + qc<br/>+ audit --strict-sync --strict-pronouns"]
    G --> H["8. memory-update + (bắt buộc)<br/>mux_vi_and_cleanup (gỡ SDH)"]
```

## Chỉ số đo thực tế (`v1.3.0` → `v1.4.0`, Khóa cứng nhận diện & xưng hô)

Đo trực tiếp trên *CIA* `S01E12` (`671` block EN / `603` block VI) và bộ 3 lớp `specs/CIA/`:

| Kiểm tra | Kết quả thực tế |
| --- | --- |
| `load_pronoun_matrix` trên `specs/CIA/` 3 lớp | `12` nhân vật, `21` rule, **`unjustified_changes=[]`** (`0` báo nhầm) |
| `init-dialogue-map` trên `CIA S01E12` | **`671` block thoại (`100%`)**, `113` cảnh, `120` rủi ro (**`34` `vocative_cue`**), **`96` `name_hits`** |
| Allow-list đại từ tiếng Việt trên `603` block VI | **`0` báo nhầm** (bỏ qua `chú ý`, `cô ta`, `anh ấy`, `ông ấy`, `bà ấy`) |
| `unittest` (toàn bộ bộ test) | **`51/51 PASS`** (`6.541s`) |

## Chỉ số đo thực tế (`v1.2.0` → `v1.3.0`, Nhóm A)

Đo trực tiếp trên *CIA* `S01E12` (`603` block VI, 1080p ~2.8 GB) và `S02E04`:

| Hạng mục | `silence` (cũ) / Mặc định trước | `v1.3.0` | Thời gian thực tế |
| --- | --- | --- | --- |
| `CIA S01E12` gốc (`eng`) & bản dịch (`vi`) | Báo nhầm `SHIFTED -300ms` | **`OK`** (`-200ms`, `drift=0ms`) | `2.01–2.02s` *(so với `0.69s`)* |
| `CIA S02E04` (`0ms` / `+1500ms` / `-2200ms`) | `0ms` / `-1400ms` / `+2200ms` | **`OK` (`+200ms`)** / **`-1300ms`** / **`+2400ms`** | `1.64–1.92s` *(so với `0.76–0.78s`)* |
| `wrap` Knuth–Plass DP (`603` block, `50` cụm) | Greedy cũ | Cân bằng + giữ cụm từ ghép | **`0.282s`** |
| `qc` SubMQM (`603` block, `31` mục glossary) | *(chưa có)* | Bắt `57` cờ (`55` CPS, `2` glossary, `1` ngắn) | **`0.247s`** |
| `memory-update` (`603` block) | *(chưa có)* | Ghi tóm tắt + câu cuối + mẫu giọng | **`0.166s`** |
| `shot-cuts --fps-sample 6` *(opt-in)* | *(chưa có)* | `415` cú cắt cảnh (`23.976 fps`) | **`76.16s`** *(cache `shot_cuts.json`)* |

## Chỉ số đo thực tế (`v1.1.0` → `v1.2.0` trên *CIA* S01E12)

Đo trực tiếp trên `671` block thoại (`113` cảnh, `63` block rủi ro xưng hô gồm 2 người / danh xưng / thoại `<i>`):

| Chỉ số | `v1.1.0` | `v1.2.0` | Thay đổi |
| --- | --- | --- | --- |
| Độ phủ ảnh ở block rủi ro xưng hô | `21 / 63` (`33.3%`) | **`63 / 63` (`100.0%`)** | **+66.7 điểm %** (`+28` frame / `+14%`) |
| Số lần cắt batch giữa cảnh (`gap < 1.5s`) | `6 / 6` (`100%`) | **`0 / 7` (`0%`)** | **Giảm 100%** (gap cắt `2.1s–73.9s`) |
| Dời mốc chụp vào giữa block (`ratio=0.35`) | `0 / 671` (`0%`) | **`671 / 671` (`100%`)** | Tránh trúng frame cắt cảnh sát `start_time` |
| Kiểm tra đại từ cấm / nhảy xưng hô trong `audit` | `0%` | **`100%`** lượt đã gán | Kế thừa 3 lớp + bỏ qua ngôi thứ 3 |

## Chất lượng đầu ra (Trước → Sau)

| Trường hợp | Trước | Sau |
| --- | --- | --- |
| **Nhạc & credit phụ đề** | `<i>♪ Three things I pray ♪</i>`<br/>`Captioning sponsored by CBS` | *(Tự động xóa, đánh lại số `1..N`)* |
| **Câu ngắn ngắt dòng thừa** | `Tôi đã bảo anh`<br/>`đừng gọi nữa.` | `Tôi đã bảo anh đừng gọi nữa.` |
| **Câu bị cắt vụn (cùng người nói)** | `#12` `Tôi định ký hợp đồng, nhưng sếp bảo`<br/>`#13` `chờ đến thứ Hai.` | `#12` `Tôi định ký hợp đồng,`<br/>`nhưng sếp bảo chờ đến thứ Hai.` |
| **Block đa câu quá dài** | `#80` `Họ đang truy lùng tôi, tôi cần ai đó ngay lúc này. Tôi cần luật sư.` | `#80` `Họ đang truy lùng tôi,`<br/>`tôi cần ai đó ngay lúc này.`<br/>`#81` `Tôi cần luật sư.` |
| **Lệch ranh giới câu** | `#40` `Có thể lấy giúp tôi cái...`<br/>`#41` `túi hồ sơ kia không? Trễ họp mất rồi.` | `#40` `Có thể lấy giúp tôi cái`<br/>`túi hồ sơ kia không?`<br/>`#41` `Trễ họp mất rồi.` |

## Yêu cầu

- **Python 3.10+** (không cần `pip install`)
- **`ffmpeg` & `ffprobe`** trong `PATH`:

| Hệ điều hành | Lệnh cài |
| --- | --- |
| Windows | `winget install Gyan.FFmpeg` |
| macOS | `brew install ffmpeg` |
| Ubuntu / Debian | `sudo apt update && sudo apt install -y ffmpeg` |

- **`mkvmerge`** *(tùy chọn — chỉ cần khi dùng `scripts/mux_vi_and_cleanup.py` để gỡ SDH và mux `.vi.srt`)*: cài qua `winget install MoritzBunkus.MKVToolNix` (Windows), `brew install mkvtoolnix` (macOS) hoặc `sudo apt install mkvtoolnix` (Ubuntu/Debian).

## Cài đặt

Cài vào thư mục skills của dự án (khuyến nghị, bám đúng bản phát hành mới nhất):

```bash
git clone --branch v1.5.0 https://github.com/hunght37/mkv-srt-vi.git .agents/skills/mkv-srt-vi
```

Hoặc cài dùng chung (global):

```bash
git clone --branch v1.5.0 https://github.com/hunght37/mkv-srt-vi.git ~/.agents/skills/mkv-srt-vi
```

## Sử dụng nhanh

```bash
# 1. Xem danh sách track, tách phụ đề tiếng Anh thường (từ chối SDH/forced mặc định) & kiểm tra đồng bộ audio
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "video.mkv" --list
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "video.mkv"
# (Chỉ khi MKV KHÔNG có eng thường mà chỉ có SDH: tự lọc sạch thành .eng.srt)
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "video.mkv" --fallback-sdh
# python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" "video.mkv" --delete-sdh-now
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" sync-check "video.mkv" "video.eng.srt"

# (Nếu lệch hằng số / sai FPS thì chỉnh trước khi dịch)
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shift "video.eng.srt" --offset-ms -1500 --in-place
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shift "video.eng.srt" --from-fps 25 --to-fps 23.976 --in-place

# 2. Trích ảnh tổng quan thông minh: chụp giữa block (0.35), bắt điểm rủi ro xưng hô, lưới 4x4, scenes
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" \
  --smart --focus-pronouns --keyframes-only --grid 4x4 --out-dir "./temp_frames"

# 2b. Xác minh exact-seek (tắt --keyframes-only, 480px, giữ lưới cũ) cho các cảnh rủi ro xưng hô
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" \
  --verify-scenes --out-dir "./temp_frames"

# 2c. Lượt 6A: Khởi tạo khung dialogue_map.json đủ 100% block thoại kèm risks & gợi ý name_hits
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" init-dialogue-map "video.eng.srt" \
  --frames-map "./temp_frames/frames_map.json" \
  --spec "specs/Show/show.spec.md" --season-spec "specs/Show/S01/season.spec.md" \
  --ep-spec "specs/Show/S01/E01.spec.md" --out "dialogue_map.json"

# 3. Xuất batch <= 100 theo ranh giới cảnh, chặn nếu còn block pending/low (--strict-map)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" batch-dump "video.eng.srt" \
  --batch 100 --context 5 --dialogue-map "dialogue_map.json" --strict-map \
  --spec "specs/Show/show.spec.md" --season-spec "specs/Show/S01/season.spec.md" \
  --ep-spec "specs/Show/S01/E01.spec.md" --out-dir "./batches"

# 4. Dò khoảng lặng âm thanh thật hàng loạt trong 1 lệnh (hoặc truyền file JSON)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "video.mkv" \
  --ranges "00:05:10,000-00:05:14,500;00:42:00,500-00:42:05,500" --json

# 5. Lắp bản dịch JSON (hỗ trợ merge/split/rebalance + Knuth–Plass DP + lọc nhạc/credit)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" build "video.eng.srt" "ops.json" "video.vi.srt" \
  --auto-clean --auto-wrap --mkv "video.mkv" --spec "specs/Show/show.spec.md"

# (Tùy chọn A3 — tốn ~76s/tập 1080p: quét cú cắt cảnh thật & snap chuẩn Netflix)
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shot-cuts "video.mkv" --fps-sample 6 --out "shot_cuts.json"
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" build "video.eng.srt" "ops.json" "video.vi.srt" \
#   --auto-clean --auto-wrap --shots "shot_cuts.json" --snap-shots --snap-2frame

# 5b. Lượt 6C: Quét SubMQM (CPS, câu quá ngắn, glossary 3 lớp, typo gốc, calque, sót tiếng Anh)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" qc "video.vi.srt" \
  --orig "video.eng.srt" --spec "specs/Show/show.spec.md" \
  --season-spec "specs/Show/S01/season.spec.md" --ep-spec "specs/Show/S01/E01.spec.md"

# 6. Kiểm tra bắt buộc đồng bộ toàn tập, độ dài video & khóa cứng xưng hô theo ma trận 3 lớp
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" audit "video.vi.srt" \
  --orig "video.eng.srt" --mkv "video.mkv" \
  --pronouns "dialogue_map.json" --spec "specs/Show/show.spec.md" \
  --season-spec "specs/Show/S01/season.spec.md" --ep-spec "specs/Show/S01/E01.spec.md" \
  --strict-pronouns

# 6b. Cập nhật Rolling Discourse Memory (TTA) nối sang tập sau
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" memory-update "specs/Show/memory.json" \
  --summary "Tóm tắt 2-3 câu nối tập sau." --vi-srt "video.vi.srt" \
  --orig "video.eng.srt" --dialogue-map "dialogue_map.json"

# 7. (Bắt buộc mặc định) Xóa .eng.srt đã tách, gỡ track SDH và mux .vi.srt vào thư mục ./mux
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "." --out-dir "./mux" --glob "video.mkv" --dry-run
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "." --out-dir "./mux" --glob "video.mkv"
```

> Xem đầy đủ toàn bộ tham số, cờ lệnh, schema JSON và mã thoát tại **[references/cli.md](./references/cli.md)**.

## Cấu trúc dự án

```text
mkv-srt-vi/
├── SKILL.md                    # Quy trình 7 bước & quy tắc bắt buộc (bản gọn)
├── references/
│   └── cli.md                  # Tài liệu đầy đủ cờ lệnh, schema JSON & mã thoát
├── scripts/
│   ├── extract_frames.py       # Song song, --smart, --focus-pronouns, --sample-ratio, --verify-scenes, --shots, frames_map.json
│   ├── srt_tool.py             # extract-srt (+ --fallback-sdh), sync-check, shift, shot-cuts, qc, memory-update, init-dialogue-map, batch-dump, silences, build, clean, wrap, audit
│   ├── sdh_to_eng.py           # Dự phòng làm sạch eng SDH -> .eng.srt khi .mkv thiếu track eng thường & dọn .sdh.srt
│   └── mux_vi_and_cleanup.py   # Xóa .eng.srt đã tách, gỡ track SDH và mux .vi.srt mặc định bằng mkvmerge
├── tests/
│   └── test_mkv_srt_vi.py      # 69 bài kiểm thử tự động (unittest + ffmpeg/mkvmerge thật)
├── README.md
└── .gitignore
```

## Kiểm thử

Chạy toàn bộ kiểm thử cục bộ (không cần cài thêm gói ngoài):

```bash
python -m unittest discover -s tests -v
```

Bộ test tự động bỏ qua các bài cần `ffmpeg`/`ffprobe`/`mkvmerge` thật nếu máy chưa cài; khi đã có sẵn, cả **69/69** bài test (từ chối SDH mặc định + phương án dự phòng `--fallback-sdh` / `sdh_to_eng.py` lọc `[...]`/`(...)`/`NAME:`/nhạc/credit & dọn `.sdh.srt`, cảnh báo `start_time`, `sync-check`, `shift`, rào chắn chống lệch trong `build`, `audit --orig --mkv --strict-sync`, kế thừa ma trận xưng hô 3 lớp & khóa cứng `change_reason`, `init-dialogue-map` + `vocative_cue` + `name_hits`, `audit --pronouns --strict-pronouns` gồm allow-list đại từ ngôi 1/2 bỏ qua ngôi 3 / từ ghép / trích dẫn / tên riêng người khác, trôi xuyên cảnh toàn tập, nhân vật chưa khai báo, lệch `present` cảnh, `offscreen`/`channel`, độ phủ `dialogue_map`, `confidence: low/pending`, `batch-dump --strict-map` + `# Character visual anchors:` + `[CTX]` + `--memory`, `--sample-ratio` / `--focus-pronouns` (turn #2 reverse-shot) / `--verify-scenes` thật, lưới `2x2`, giữ lưới cũ khi zoom, fallback keyframe GOP đơn, lọc credit đã dịch, wrap Knuth–Plass DP `≤ 42` ký tự, SubMQM `qc` + glossary 3 lớp, `shot-cuts` snapping + `extract_frames --shots`, onset cross-correlation, `memory-update`, `silences --ranges`, nạp cụm từ từ `spec.md`, và dọn `.eng.srt` sau khi mux + gỡ SDH + mux `.vi.srt` mặc định) đều được kiểm chứng end-to-end.

---

<div align="center">

Phát hành tại [GitHub Releases](https://github.com/hunght37/mkv-srt-vi/releases) · Quy trình chi tiết dành cho agent: [SKILL.md](./SKILL.md)

</div>
