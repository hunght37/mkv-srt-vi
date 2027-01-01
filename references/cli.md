# Tài liệu CLI — `mkv-srt-vi`

Cả hai script trong `scripts/` chỉ dùng **thư viện chuẩn Python 3.10+** (không cần `pip install`), kết hợp `ffmpeg` và `ffprobe` có sẵn trong `PATH`.

## Cài đặt `ffmpeg` & `ffprobe`

- **Windows (winget):** `winget install Gyan.FFmpeg` (hoặc `choco install ffmpeg` / `scoop install ffmpeg`)
- **macOS (Homebrew):** `brew install ffmpeg`
- **Ubuntu / Debian:** `sudo apt update && sudo apt install -y ffmpeg`

Luôn đặt đường dẫn file trong dấu ngoặc kép (`"..."`) để xử lý an toàn khoảng trắng và ký tự tiếng Việt. Dấu gạch chéo xuôi (`/`) chạy tốt trên cả PowerShell, bash, macOS và Linux.

---

## 1. `scripts/extract_frames.py`

Trích xuất ảnh JPEG ngữ cảnh từ `.mkv` theo mốc bắt đầu của các block trong `.srt`. Mặc định chạy `ffmpeg` song song, tự bỏ qua block nhạc thuần (`♪`) và credit phụ đề, đồng thời xóa ảnh `frame_*.jpg` / `grid_*.jpg` cũ trong thư mục đầu ra trước khi ghi mới.

### Cú pháp

```text
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" <mkv_path> <srt_path> [step] [flags]
```

### Tham số & cờ

| Tham số / Cờ | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `mkv_path` | *(bắt buộc)* | Đường dẫn file video `.mkv` |
| `srt_path` | *(bắt buộc)* | Đường dẫn file phụ đề `.srt` tiếng Anh |
| `step` | `3` | Bước nhảy block thoại (`>= 1`). Giảm xuống `1` hoặc `2` cho cảnh cắt nhanh |
| `--out-dir DIR` | `./temp_frames` | Thư mục lưu ảnh đầu ra |
| `--workers N` | `max(1, min(4, cpu_count))` | Số tiến trình `ffmpeg` chạy song song (`>= 1`) |
| `--width PX` | `640` (`320` nếu có `--grid`) | Chiều rộng mỗi ảnh hoặc mỗi ô lưới |
| `--quality 2-31` | `5` | Chất lượng JPEG (`-q:v`, nhỏ hơn = nét hơn). Ảnh lưới dùng `min(quality, 4)` |
| `--grid COLSxROWS` | *(tắt)* | Ghép ảnh thành contact sheet (`grid_XXXX_YYYY.jpg`, tối đa 36 ô/lưới) có nhãn `#block HH:MM:SS` |
| `--no-label` | *(tắt)* | Không vẽ nhãn `#block HH:MM:SS` lên từng ô ảnh lưới |
| `--keep-frames` | *(tắt)* | Giữ lại các file `frame_XXXX.jpg` lẻ sau khi ghép `--grid` thành công |
| `--start-block N` | *(từ đầu)* | Chỉ trích xuất từ số block `N` trở đi |
| `--end-block N` | *(đến cuối)* | Chỉ trích xuất đến số block `N` (`>= --start-block`) |
| `--keep-non-dialogue` | *(tắt)* | Không tự động bỏ qua block nhạc thuần (`♪`) và credit phụ đề |
| `--smart` | *(tắt)* | Chọn mốc theo khoảng lặng chuyển cảnh thay vì `step` cứng |
| `--gap-threshold MS` | `1500` | Ngưỡng khoảng nghỉ (ms) để bắt buộc chụp ngay khi bật `--smart` |
| `--dense-step N` | `5` | Bước nhảy trong cùng cảnh thoại dồn dập khi bật `--smart` |
| `--keyframes-only` | *(tắt)* | Thêm `-skip_frame nokey` giúp seek nhanh hơn trên MKV nặng (có thể lệch `±1–2s`) |
| `--sample-ratio 0-0.9` | `0.35` | Vị trí lấy mẫu trong thời lượng block (mặc định `35%`; `0` = đúng `start_time`) |
| `--focus-pronouns` | *(tắt)* | Khi bật `--smart`, bắt buộc chụp thêm turn thứ 2 mỗi cảnh mới (mặt người nghe B), block 2 người, danh xưng, gọi tên (`vocative_cue`), thoại ngoài hình `<i>` |
| `--scene-gap MS` | `2000` | Ngưỡng khoảng nghỉ (ms) để gom `scenes` trong `frames_map.json` |
| `--verify-scenes` | *(tắt)* | Phóng cận exact-seek (tắt `--keyframes-only`, `480px`, `ratio=0.40`, lưới `3x3`) cho 2 câu mở cảnh + mọi block rủi ro trong cảnh rủi ro |
| `--scene-ids LIST` | *(tất cả)* | Giới hạn danh sách cảnh cho `--verify-scenes` (VD: `S04,S11`) |
| `--shots FILE` | *(tắt)* | File `shot_cuts.json` từ `srt_tool.py shot-cuts` để tách cảnh & chụp ngay sau cú cắt máy thật |

### Đặt tên file & mã thoát

- Chế độ lưới (`--grid 4x4`): lưu `grid_XXXX_YYYY.jpg` (chế độ `--verify-scenes` lưu `zoom_XXXX_YYYY.jpg` và giữ nguyên lưới cũ).
- Chế độ ảnh lẻ (không có `--grid`): lưu `frame_XXXX.jpg`.
- **Manifest `frames_map.json`:** luôn được xuất trong `--out-dir`, gồm danh sách `scenes` (`id`, `start_block`, `end_block`, `risk_blocks`) và ánh xạ `file → blocks` / `timestamps` (tự hợp nhất thay vì ghi đè khi chạy phóng cận hoặc `--verify-scenes`).
- Mã thoát: `0` khi tạo được ít nhất 1 ảnh (hoặc 1 lưới); `1` khi thiếu `ffmpeg`, thiếu file đầu vào, không còn block sau lọc, hoặc toàn bộ frame/lưới lỗi.
- Khi chạy phóng cận theo khoảng (`--start-block` hoặc `--end-block`), script **tự giữ nguyên** ảnh `grid_*.jpg` / `frame_*.jpg` cũ trong thư mục đầu ra (chỉ ghi đè đúng tên file trùng nếu có).
- Nếu không tìm thấy font hệ thống cho nhãn `drawtext`, script in cảnh báo và vẫn tạo ảnh lưới không có nhãn.

### Ví dụ

```bash
# Chế độ thông minh cho MKV nặng: chụp bắt buộc sau gap >= 1.5s, nới thưa thoại dày, seek keyframe, lưới 4x4
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" --smart --keyframes-only --grid 4x4 --out-dir "./temp_frames"

# Bước nhảy cố định: lưới 4x4, step=3, chạy song song, tự bỏ nhạc/credit
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" 3 --grid 4x4 --out-dir "./temp_frames"

# Phóng cận đúng 1 đoạn chuyển cảnh nhanh (không cần trích xuất lại cả tập, giữ nguyên lưới cũ)
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" 1 --start-block 100 --end-block 140 --out-dir "./temp_frames"

# Ảnh lẻ kích thước 640px, tùy chỉnh số worker
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" 2 --width 640 --workers 4 --out-dir "./temp_frames"
```

---

## 2. `scripts/srt_tool.py`

Bộ công cụ tách, quét, dò khoảng lặng, lắp ghép, lọc, ngắt dòng và kiểm tra file `.srt`.

### `extract-srt` — Tách track tiếng Anh thường (tùy chọn dự phòng `--fallback-sdh`)

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "<mkv>" [--list] [--out "<out.srt>"] [--fallback-sdh]
```

- `--list`: chỉ liệt kê toàn bộ track phụ đề trong `.mkv` (không tách file).
- `--out`: đường dẫn file đầu ra (mặc định: `<tên_mkv>.eng.srt` cạnh file video).
- `--fallback-sdh`: chỉ khi **không có** track tiếng Anh thường nào, tự gọi `scripts/sdh_to_eng.py` để tách track `eng` SDH, xóa toàn bộ `[...]`, `(...)`, nhãn người nói `NAME:`, nhạc `♪` và credit thành `.eng.srt` sạch rồi tự xóa file `.sdh.srt` tạm.
- **Quy tắc lọc cứng mặc định:** chỉ nhận codec dạng text (`subrip`, `srt`, `ass`, `ssa`, `webvtt`, `mov_text`, `text`), ngôn ngữ thuộc `eng`/`en`/`en-us`/`en-gb`, không đặt cờ `hearing_impaired=1` hay `forced=1`, và `title` không khớp `sdh|cc|hi|hearing_impaired|captioned|deaf|forced|commentary`.
- Thứ tự ưu tiên giữa các track hợp lệ: `subrip`/`srt` → `default=1` → `stream index` nhỏ nhất.
- Tự đọc `start_time` của track phụ đề: nếu lệch `> 20ms` so với mốc 0, script in cảnh báo `[WARN]` để kiểm tra lại bằng `sync-check`.
- Mã thoát: `1` (không tạo file) nếu không có track tiếng Anh thường nào (khi không bật `--fallback-sdh`, **không bao giờ tự fallback sang SDH**).

### `inspect` — Quét trước khi dịch / ghép / tách

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" inspect "<srt>" [--max-line 42] [--max-gap 600] [--max-dur 7000]
```

Báo cáo: BOM/LF đơn, block nhạc thuần (`♪`), nhạc trộn thoại, credit phụ đề, dòng `> max-line`, câu ngắn `<= max-line` bị ngắt dòng, cặp nghi ngờ ghép câu (cùng người nói, khoảng nghỉ `<= max-gap` ms, tổng thời lượng `<= max-dur` ms), và cặp nghi ngờ lệch ranh giới câu.

### `init-dialogue-map` — Khởi tạo khung `dialogue_map.json` đủ 100% block thoại

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" init-dialogue-map "<srt>" [--frames-map "<frames_map.json>"] [--spec "<show.spec.md>"] [--season-spec "<season.spec.md>"] [--ep-spec "<ep.spec.md>"] [--scene-gap 2000] [--out "<dialogue_map.json>"]
```

Dựng sẵn toàn bộ `scenes` và mọi block thoại (bỏ nhạc/credit) với `from: ""`, `to: ""`, `confidence: "pending"`, `evidence: ""`, `risks` (gồm `vocative_cue`) và gợi ý `name_hits` đối chiếu từ `name`/`aliases` trong `pronoun-matrix` (không tự khóa khi chưa xem ảnh).

### `batch-dump` — Xuất batch gọn `≤ 100` block kèm neo nhân vật, cảnh, `[CTX]` & nhãn `A → B`

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" batch-dump "<srt>" [--batch 100] [--out-dir "<dir>"] [--batch-num N] [--max-line 42] [--max-gap 600] [--max-dur 7000] [--include-non-dialogue] [--no-scene-boundary] [--context 5] [--dialogue-map "<map.json>"] [--memory "<memory.json>"] [--spec "<show.spec.md>"] [--season-spec "<season.spec.md>"] [--ep-spec "<ep.spec.md>"] [--strict-map]
```

Mặc định tự bỏ qua block nhạc thuần (`♪`) và credit, ưu tiên cắt batch tại ranh giới cảnh (`gap >= 1500ms` trong khoảng `75%–100%` kích thước batch; tắt bằng `--no-scene-boundary`), gắn cờ `risk:multi_speaker` / `risk:title_cue` / `risk:vocative_cue` / `risk:italic_offscreen` / `risk:pronoun_after_cut`. Khi truyền `--context 5`, in 5 block cuối của batch trước dạng `[CTX]` (chỉ đọc). Khi truyền `--memory`, in thêm `# Discourse Memory (TTA):` để giữ mạch & giọng nhân vật giữa các tập. Khi truyền `--dialogue-map` + `--spec`/`--season-spec`/`--ep-spec`, tự in `# Character visual anchors:` (`appearance`, `disguises`, `aliases`), bảng `# Active pronoun rules (LOCKED):` (kèm `change_reason` nếu có), `# Pronoun lock warnings:`, và nhãn `<S04 public | PETER→NIKKI | xưng=tôi gọi=cô>` ngay trên từng dòng. Cờ `--strict-map` chặn xuất batch (exit `1`) nếu còn block chưa gán `from→to`, `confidence: low/pending`, hoặc `pronoun-matrix` có thay đổi thiếu `change_reason`.

### `silences` — Dò khoảng lặng âm thanh thật khi tách/dời câu (đơn hoặc hàng loạt)

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "<mkv>" <start_ts> <end_ts> [--noise -28] [--min-dur 0.10] [--json]
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "<mkv>" --ranges "<ranges_or_json>" [--workers N] [--noise -28] [--min-dur 0.10] [--json]
```

Ví dụ:

```bash
# 1 cửa sổ đơn
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "video.mkv" 00:42:00,500 00:42:05,500 --noise -26 --min-dur 0.12

# Nhiều cửa sổ trong 1 lệnh (chuỗi inline phân tách bằng ';', hoặc truyền đường dẫn file JSON list)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "video.mkv" --ranges "00:05:10,000-00:05:14,500;00:42:00,500-00:42:05,500" --json
```

In các khoảng lặng dạng `HH:MM:SS,mmm --> HH:MM:SS,mmm (dur=Xs)` theo mốc thời gian tuyệt đối trong video (hoặc JSON có cấu trúc khi thêm `--json`).

### `build` — Lắp bản dịch JSON đúng timestamp gốc (hỗ trợ `merge` / `split` / `rebalance`)

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" build "<eng_srt>" "<translations.json>" "<out_vi_srt>" [--auto-clean] [--auto-wrap] [--max-line 42] [--mkv "<mkv>"] [--spec "<show.spec.md>"] [--terms "<terms.txt|json>"] [--gap-ms 100] [--noise -28] [--min-dur 0.10] [--allow-time-overflow] [--shots "<shot_cuts.json>" [--snap-shots] [--snap-2frame]]
```

- **Ràng buộc chống lệch:**
  - Chặn `merge` / `rebalance` nhảy cóc qua block thoại ở giữa (chỉ cho bỏ qua block nhạc/credit).
  - Cảnh báo `[WARN]` nếu `merge` qua khoảng nghỉ `> 1500ms` hoặc tổng thời lượng `> 8s`.
  - Chặn `"times"` chỉ định tay vượt biên block gốc quá `±50ms` (trừ khi thêm `--allow-time-overflow`) và kiểm tra chồng lấn / `start >= end` toàn bộ đầu ra trước khi ghi file.

- **Định dạng 1 (phẳng, tương thích ngược):** `{"1": "Xin chào.", "2": null}`.
- **Định dạng 2 (có cấu trúc, làm trực tiếp ghép/tách/tái cân bằng):**

```json
{
  "translations": {"1": "Xin chào."},
  "merge": [{"blocks": [12, 13], "text": "Câu đã ghép."}],
  "split": [{"block": 80, "parts": ["Câu 1.", "Câu 2."]}],
  "rebalance": [{"blocks": [40, 41], "parts": ["Câu 1 trọn vẹn.", "Câu 2."]}]
}
```

  Có thể thêm `"times": [["00:05:10,000", "00:05:12,600"], ...]` hoặc `"gap_ms": 100` trong từng mục `split`/`rebalance`. Khi truyền `--mkv`, script tự dò `silencedetect` để bám đúng khoảng lặng âm thanh thật; nếu không truyền `--mkv` thì chia theo tỷ lệ độ dài ký tự chừa `--gap-ms`.
- `--auto-clean`: kiểm tra credit phụ đề và nhạc thuần trên **block tiếng Anh gốc trước khi tra JSON** (nên vẫn lọc sạch dù bản dịch đã dịch dòng credit sang tiếng Việt hoặc bỏ sót key), sau đó chạy lại `clean_blocks` trên đầu ra tiếng Việt để loại bỏ cả dòng nhạc/credit còn sót và bóc tiền tố `- ` thừa.
- `--auto-wrap`: gộp câu ngắn `<= max-line` ký tự về 1 dòng và cân lại các dòng dài tối đa 2 dòng (bỏ qua thẻ `<i>`/`</i>` khi tính độ dài hiển thị, giữ nguyên block nhiều người nói). Dùng kèm `--spec` hoặc `--terms` để tránh ngắt giữa các cụm từ/tên riêng của phim.
- Ghi UTF-8 (không BOM, CRLF) và đánh lại số thứ tự `1..N`. Trả mã `1` nếu thiếu key dịch hoặc dùng trùng block giữa các thao tác.

### `clean` — Lọc nhạc/credit và đánh số `1..N`

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" clean "<srt>" (--in-place | --out "<out.srt>")
```

Mặc định (nếu không truyền `--in-place` hay `--out`) lưu ra `<stem>.clean.srt`.

### `wrap` — Chuẩn hóa độ dài dòng

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" wrap "<srt>" [--max-line 42] [--spec "<show.spec.md>"] [--terms "<terms.txt|json>"] (--in-place | --out "<out.srt>")
```

Mặc định lưu ra `<stem>.wrap.srt`. Không chứa cụm từ cứng theo phim; truyền `--spec` (tự đọc mục `Thuật ngữ / Tên riêng` hoặc khối ```` ```protected-terms ````) hoặc `--terms` (file text/JSON) để bảo vệ cụm từ riêng. Không phá dòng của block nhiều người nói (`>= 2` dòng bắt đầu bằng `- `) và không động vào thẻ `<i>` nội dòng phức tạp.

### `shift` — Dịch mốc thời gian / đổi hệ số FPS cho file `.srt`

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shift "<srt>" [--offset-ms 0] [--scale 1.0] [--from-fps 25 --to-fps 23.976] (--in-place | --out "<out.srt>")
```

Công thức đổi FPS: `t_mới = t_cũ × (from_fps / to_fps) + offset_ms` (kẹp `>= 0ms`, xuất UTF-8 CRLF không BOM, đánh số `1..N`).

### `shot-cuts` — Phát hiện cú cắt camera thật (chuẩn Netflix)

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shot-cuts "<mkv>" [--threshold 0.35] [--fps-sample 6] [--out "<shot_cuts.json>"]
```

Quét video thu nhỏ `160px` (`-an`, mặc định `6 fps`) để xuất `shot_cuts.json` chứa `fps`, `frame_ms` và mảng `cuts_ms`. Dùng kèm `extract_frames.py --shots` hoặc `build --shots --snap-shots --snap-2frame` (cờ tùy chọn).

### `qc` — Quét SubMQM tự động phục vụ lượt Reflect & Refine

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" qc "<vi_srt>" [--orig "<eng_srt>"] [--spec "<show>"] [--season-spec "<season>"] [--ep-spec "<ep>"] [--max-cps 22] [--min-dur-ms 833] [--out "<qc_flags.json>"] [--json]
```

Bắt `HIGH_CPS`, `TOO_SHORT` (`< 20 frame @ 24fps`), `TYPO_SOURCE` (từ khối ```` ```glossary ````), `CALQUE_STYLE`, `ASCII_LEAK`, và `GLOSSARY_MISS` (từ bảng `` `EN` → `VI` `` trong 3 lớp spec hoặc khối ```` ```glossary ```` JSON `{"terms": {...}, "typos": {...}}`).

### `memory-update` — Rolling Discourse Memory (TTA)

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" memory-update "<memory.json>" [--summary "..."] [--vi-srt "<vi.srt>"] [--orig "<eng.srt>"] [--dialogue-map "<map.json>"] [--terms-added "..."] [--max-samples 3]
```

Cập nhật tóm tắt tập gần nhất, 5 câu cuối, thuật ngữ mới và câu mẫu giọng điệu từng nhân vật để truyền qua `batch-dump --memory`.

### `sync-check` — Kiểm tra lệch / trôi phụ đề so với audio trong `.mkv`

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" sync-check "<mkv>" "<srt>" [--method onset|silence] [--samples 8] [--window-sec 45] [--max-offset 3000] [--step-ms 100] [--noise -28] [--min-dur 0.10] [--workers N] [--json]
```

Mặc định dùng **`--method onset`**: lọc dải tần giọng nói **`300–3400 Hz`** (`aresample=8000`), kết hợp biên bậc **Haar (`after - before` ~240ms)** tại mốc **`start_ms`** và **Youden's J** trên mặt nạ tiếng nói (cắt `200ms` cuối câu) để loại bỏ báo giả do nhạc nền trầm, âm tiết nhấn giữa câu và đuôi phụ đề dài. Dùng `--method silence` để quay về chế độ `silencedetect` nhị phân.

### `audit` — Kiểm tra bắt buộc file `.vi.srt` đầu ra

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" audit "<out_vi_srt>" [--max-line 42] [--orig "<eng_srt>"] [--mkv "<mkv>"] [--strict-sync] [--pronouns "<dialogue_map.json>"] [--spec "<show.spec.md>"] [--season-spec "<season.spec.md>"] [--ep-spec "<ep.spec.md>"] [--strict-pronouns]
```

#### Schema khối ```` ```pronoun-matrix ```` trong đặc tả 3 lớp

```json
{
  "characters": {
    "COLIN": {
      "name": "Colin Glass",
      "gender": "M",
      "age": 46,
      "role": "CIA officer",
      "appearance": "áo khoác da tối, gốc Anh",
      "aliases": ["Glass"],
      "disguises": "tóc giả / đồng phục (nếu có)"
    }
  },
  "rules": [
    {
      "from": "COLIN",
      "to": "BILL",
      "mode": "default",
      "self": ["tôi"],
      "addr": ["anh", "Bill"],
      "allow_extra": ["bạn hiền"],
      "forbid": [["anh", "em"]]
    },
    {
      "from": "MICHAEL",
      "to": "OLIVIA",
      "mode": "private",
      "from_block": 520,
      "to_block": 600,
      "self": ["anh"],
      "addr": ["em"],
      "forbid": [["tôi", "cô"]],
      "change_reason": "Chính thức tỏ tình và yêu nhau sau biến cố",
      "trigger_block": 520
    }
  ]
}
```

Thứ tự kế thừa / ghi đè: `ep-spec` → `season-spec` → `spec` (ưu tiên `from_block`/`to_block` và `mode` khớp chính xác trước `default`). **Khóa cứng mặc định (`locked: true`):** mọi rule ở lớp con, `mode` khác hoặc `from_block..to_block` làm đổi `self`/`addr` so với baseline của cặp `from → to` **bắt buộc ghi `change_reason`** (hoặc `reason`/`event`).

#### Schema `dialogue_map.json` (Lượt 6A)

```json
{
  "scenes": [{"id": "S04", "start_block": 155, "end_block": 172, "mode": "public", "present": ["PETER", "NIKKI"]}],
  "lines": {
    "619": {
      "scene": "S16",
      "from": "COLIN",
      "to": "TONI",
      "reply_from": "TONI",
      "reply_to": "JOANNE",
      "confidence": "high",
      "evidence": "zoom_0615_0624.jpg",
      "offscreen": false
    },
    "654": {
      "scene": "S17",
      "from": "COLIN",
      "to": "BILL",
      "confidence": "high",
      "evidence": "grid_0650_0660.jpg",
      "channel": "phone"
    }
  }
}
```

*(Gắn `"offscreen": true` hoặc `"channel": "phone"|"radio"` khi nhân vật không đứng trong `present` của cảnh; `"guest": true` cho nhân vật quần chúng chưa đưa vào `characters`.)*

- **Lỗi `[FAIL]` (mã thoát `1`):**
  - Số thứ tự không liên tục `1..N`.
  - `start >= end` hoặc chồng lấn `start < prev_end`.
  - Lệch số lượng thẻ `<i>` và `</i>`.
  - Còn sót ký hiệu `♪` hoặc credit phụ đề (`Captioning sponsored by`, `Captioned by`, `Media Access Group`, `wgbh.org`, `Subtitles by`).
  - Block có `> 2` dòng hoặc có dòng dài hơn `max-line` ký tự hiển thị (đã trừ thẻ `<i>`/`</i>`).
  - Sub cuối vượt quá độ dài `--mkv` hơn `2s`.
  - Khi bật `--strict-sync` kèm `--orig`: block gốc bị sót không chồng thời gian, block Việt mồ côi, độ lệch trung vị `>= 150ms`, hoặc trôi dần quý đầu → quý cuối `>= 300ms`.
  - Khi bật `--strict-pronouns` kèm `--pronouns`: phát hiện đại từ bị cấm (`forbid`), đại từ ngoài whitelist (`self`/`addr`/`allow_extra`, bỏ qua ngôi 3, trích dẫn `"..."` và `<chức danh> <Tên người khác>`), đổi xưng hô thiếu `change_reason`, trôi xưng hô xuyên cảnh toàn tập, `dialogue_map` thiếu block (`< 100%`), nhân vật chưa khai báo, lệch danh sách `present` (không phải `offscreen`/`channel`), hoặc block `confidence: low/pending`.
- **Cảnh báo `[WARN]` (không làm fail):** LF đơn (không phải CRLF), UTF-8 BOM, câu ngắn `<= max-line` bị ngắt dòng, block 1 dòng còn dấu `- ` đầu câu, nghi ngờ lệch ranh giới câu giữa 2 block liền kề, block dài `> 9s`, stream A/V có `start_time` khác 0, cảnh báo đồng bộ so với `--orig`, lệch số dòng `reply_from`/`reply_to`, cặp nhân vật chưa khóa rule trong `pronoun-matrix`, và các mục khóa cứng bên trên khi chưa bật `--strict-pronouns`.

---

## 3. `scripts/mux_vi_and_cleanup.py`

Cần **`mkvmerge`** (thuộc bộ [MKVToolNix](https://mkvtoolnix.download/)). **Bắt buộc mặc định** ngay sau khi dịch xong và kiểm tra `audit` đạt (chỉ bỏ qua khi người dùng yêu cầu rõ; nếu thiếu `mkvmerge` thì giữ `.vi.srt` và báo rõ lệnh cài). Script tự động:
1. Chỉ chọn các file `.mkv` đã có file `.vi.srt` tương ứng (dung lượng `> 0`).
2. Xóa các file `.eng.srt` đã tách (trừ khi đặt `--keep-eng-srt`).
3. Gỡ toàn bộ track phụ đề `SDH` / `HI` / `CC` / `hearing_impaired`, giữ track phụ đề gốc thường (tắt mặc định) và mux `.vi.srt` (`language=vie`, mặc định) vào file `.mkv` mới tại `--out-dir` (không ghi đè `.mkv` gốc).
4. Kiểm tra lại bằng `mkvmerge -J` để bảo đảm không còn track `SDH` nào trong file đầu ra.

### Cú pháp

```text
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" [--src-dir DIR] [--out-dir DIR] [--glob PATTERN] [--recursive] [--track-name NAME] [--keep-eng-srt] [--dry-run]
```

| Cờ | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `--src-dir DIR` | thư mục hiện tại | Thư mục chứa `.mkv`, `.eng.srt` và `.vi.srt` |
| `--out-dir DIR` | `<src-dir>/mux` | Thư mục lưu file `.mkv` mới đã mux |
| `--glob PATTERN` | `*.mkv` | Mẫu file MKV cần xử lý |
| `--recursive` | *(tắt)* | Quét cả thư mục con |
| `--track-name NAME` | `Tiếng Việt` | Tên track phụ đề tiếng Việt |
| `--keep-eng-srt` | *(tắt)* | Giữ lại file `.eng.srt` thay vì xóa |
| `--dry-run` | *(tắt)* | Chỉ xem trước danh sách file sẽ xóa và mux |

### Ví dụ

```bash
# Xem trước trước khi xóa .eng.srt và mux
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "./shows" --out-dir "./mux" --dry-run

# Chạy thật cho toàn bộ tập đã có .vi.srt
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "./shows" --out-dir "./mux"
```

---

## 4. `scripts/sdh_to_eng.py`

Phương án dự phòng khi file `.mkv` **không có track tiếng Anh thường** mà chỉ có track `eng` **SDH**. Script luôn ưu tiên track `eng` thường nếu có; chỉ khi không có mới tách `SDH`, lọc sạch chú thích âm thanh `[...]`, `(...)`, nhãn người nói `NAME:` / `(Man):`, nhạc `♪`, credit, cân bằng thẻ `<i>`, chuẩn hóa dấu `- ` và đánh số `1..N`.

### Cú pháp

```text
python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" <mkv|sdh_srt|dir> [--out "<eng.srt>"] [--recursive] [--delete-sdh-now] [--cleanup-sdh] [--require-vi] [--dry-run]
```

| Cờ | Ý nghĩa |
| --- | --- |
| `--out FILE` | Đường dẫn `.eng.srt` đầu ra (chỉ dùng cho 1 file) |
| `--recursive` | Quét cả thư mục con |
| `--delete-sdh-now` | Xóa ngay file `.sdh.srt` tạm sau khi tạo xong `.eng.srt` |
| `--cleanup-sdh` | Chỉ dọn xóa các file `*.sdh.srt` đã tách trước đó |
| `--require-vi` | Khi `--cleanup-sdh`, chỉ xóa `.sdh.srt` nếu đã có `.vi.srt` tương ứng |
| `--dry-run` | Chỉ xem trước, không tách/ghi/xóa file |

### Ví dụ

```bash
# Tự chọn eng thường; nếu thiếu mới làm sạch SDH -> .eng.srt và xóa .sdh.srt tạm ngay
python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" "video.mkv" --delete-sdh-now

# Làm sạch 1 file .sdh.srt rời sẵn có
python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" "video.sdh.srt" --out "video.eng.srt"

# Dọn sạch *.sdh.srt sau khi cả thư mục đã có .vi.srt
python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" "./shows" --cleanup-sdh --require-vi
```

---

## 4. `scripts/sdh_to_eng.py`

Dự phòng **tùy chọn** khi người dùng yêu cầu xử lý `.mkv` **không có** track tiếng Anh thường (`eng` non-SDH) mà chỉ có track `SDH` / `HI` dạng text. (`srt_tool.py extract-srt` vẫn giữ quy tắc cứng từ chối SDH.)

1. Ưu tiên tách track tiếng Anh thường nếu có.
2. Nếu không có, tách track `SDH` ra `<tên_mkv>.sdh.srt`, lọc bỏ chú thích `[...]`, `(...)` mang nghĩa SDH, nhãn người nói `NAME:`, nhạc `♪` và credit để tạo `<tên_mkv>.eng.srt` sạch (UTF-8 CRLF, đánh số `1..N`).
3. Sau khi dịch xong `.vi.srt`, chạy `--cleanup-sdh --require-vi` để xóa sạch các file `.sdh.srt` tạm.

### Cú pháp

```text
python ".agents/skills/mkv-srt-vi/scripts/sdh_to_eng.py" <mkv_or_sdh_or_dir> [--out "<eng.srt>"] [--recursive] [--delete-sdh-now] [--cleanup-sdh] [--require-vi] [--dry-run]
```

| Cờ | Ý nghĩa |
| --- | --- |
| `--out FILE` | File `.eng.srt` đầu ra (chỉ dùng cho 1 file đơn) |
| `--recursive` | Quét cả thư mục con |
| `--delete-sdh-now` | Xóa ngay `.sdh.srt` sau khi tạo xong `.eng.srt` |
| `--cleanup-sdh` | Chỉ xóa các file `*.sdh.srt` tạm |
| `--require-vi` | Khi `--cleanup-sdh`, chỉ xóa `.sdh.srt` nếu đã có `.vi.srt` tương ứng |
| `--dry-run` | Chỉ xem trước, không tách/ghi/xóa |
