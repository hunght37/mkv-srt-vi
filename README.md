<div align="center">

# `mkv-srt-vi`

**Dịch phụ đề `.srt` Anh → Việt tự nhiên dựa trên ngữ cảnh hình ảnh trích xuất trực tiếp từ `.mkv`.**

Không Whisper · Không phiên âm audio · Không `pip install` · Tuyệt đối từ chối SDH

[![Release](https://img.shields.io/github/v/release/hunght37/mkv-srt-vi?style=flat-square&color=2ea043)](https://github.com/hunght37/mkv-srt-vi/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#yêu-cầu)
[![Dependencies](https://img.shields.io/badge/deps-stdlib%20%2B%20ffmpeg-0f766e?style=flat-square)](#yêu-cầu)
[![Tests](https://img.shields.io/badge/tests-37%20unittest-2563eb?style=flat-square)](#kiểm-thử)

[Tính năng](#tính-năng-nổi-bật) · [Quy trình](#quy-trình-hoạt-động) · [Cài đặt](#cài-đặt) · [Sử dụng nhanh](#sử-dụng-nhanh) · [Tài liệu CLI](./references/cli.md)

</div>

---

## Vì sao cần `mkv-srt-vi`?

Dịch phụ đề thuần văn bản thường nhầm **người nói, giới tính, tuổi tác và vai vế** — dẫn đến xưng hô gượng gạo hoặc nhảy đại từ giữa chừng. `mkv-srt-vi` lấy khung hình thật từ file `.mkv` để khóa cứng bảng xưng hô theo từng bộ phim, đồng thời tự động chuẩn hóa phụ đề chuẩn phát sóng (gộp câu cắt vụn, tách câu quá dài, lọc nhạc/credit và giới hạn `≤ 42` ký tự/dòng).

## Tính năng nổi bật

| Tính năng | Mô tả |
| --- | --- |
| **Tách phụ đề an toàn** | `extract-srt` chỉ chọn track tiếng Anh thường dạng text (`eng`), cảnh báo `start_time` lệch. **Từ chối cứng** `SDH`, `HI`, `CC`, `forced`, ảnh PGS — không bao giờ tự fallback. |
| **Chống lệch & trôi phụ đề** | `sync-check` đối chiếu trực tiếp `.srt` với audio trong `.mkv` (điểm Youden's J, bắt lệch hằng số / trôi FPS / vượt độ dài video). `shift` dịch `ms` hoặc quy đổi FPS. `build` chặn nhảy cóc block thoại, chặn `times` vượt biên và chồng lấn. |
| **Trích ảnh thông minh & nhẹ token** | Chạy `ffmpeg` song song (`--workers`), ghép lưới **`--grid 4x4`** gắn nhãn `#block HH:MM:SS`, **`--smart`** bắt buộc chụp sau khoảng lặng dài (`>= 1.5s`) và nới thưa khi thoại dày, **`--keyframes-only`** seek nhanh trên MKV nặng (`2–3 GB`, kèm fallback tự động cuối GOP), xuất manifest **`frames_map.json`**. |
| **Đặc tả phân cấp 3 lớp** | Tách biệt hoàn toàn xưng hô, điều kiện chuyển đổi và thuật ngữ theo `specs/<TênPhim>/show.spec.md` → `S<XX>/season.spec.md` → `S<XX>/E<YY>.spec.md` (phim lẻ: `movie.spec.md`). `--spec` / `--terms` tự nạp cụm từ bảo vệ ngắt dòng. |
| **Lắp ghép & chuẩn hóa một bước** | `batch-dump` xuất batch gọn `≤ 100` block kèm cờ nghi ngờ. `build` hỗ trợ **JSON phẳng** lẫn **`merge` / `split` / `rebalance`**, tự dò **`silencedetect`** qua `--mkv`, lọc sạch nhạc `♪` và credit **kể cả credit đã dịch**. |
| **Kiểm soát chất lượng chặt chẽ** | `audit --orig --mkv` kiểm tra đồng bộ **toàn tập** (độ phủ, block sót/mồ côi, lệch trung vị, độ trôi quý đầu → cuối, độ dài `.mkv`), liên tục `1..N`, chồng lấn, lệch thẻ `<i>`, sót `♪`/credit, `> 2` dòng, dòng `> 42` ký tự hiển thị; bỏ qua viết tắt (`St.`, `Dr.`, `Mr.`, `U.S.`...). |
| **Dọn dẹp & đóng gói MKV sạch** | `mux_vi_and_cleanup.py` tự xóa `.eng.srt` đã tách của các tập đã dịch xong, gỡ track `SDH`/`HI`/`CC` có sẵn trong `.mkv`, giữ sub Anh thường (tắt mặc định) và mux `.vi.srt` (`vie`, mặc định) sang thư mục đầu ra bằng `mkvmerge`. |
| **Không phụ thuộc thư viện ngoài** | Toàn bộ mã nguồn và `37` unit/integration test chỉ dùng **Python stdlib** + `ffmpeg` / `ffprobe` *(tùy chọn `mkvmerge` cho bước mux cuối)*. |

## Quy trình hoạt động

```mermaid
flowchart LR
    A["1. Nạp hoặc tạo spec 3 lớp<br/>show / season / E[YY]"] --> B["2. Tra cứu quan hệ<br/>nhân vật (nếu có)"]
    B --> C["3. extract-srt + sync-check<br/>+ extract_frames --grid 4x4"]
    C --> D["4. Xem ảnh lưới<br/>qua frames_map.json"]
    D --> E["5. Khóa cứng<br/>bảng xưng hô"]
    E --> F["6. Dịch batch ≤ 100 block<br/>lọc nhạc/credit + merge/split"]
    F --> G["7. build + audit<br/>cập nhật spec · xóa temp_frames"]
    G --> H["8. (Tùy chọn) mux_vi_and_cleanup<br/>xóa .eng.srt · gỡ SDH · mux .vi.srt"]
```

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
git clone --branch v1.1.0 https://github.com/hunght37/mkv-srt-vi.git .agents/skills/mkv-srt-vi
```

Hoặc cài dùng chung (global):

```bash
git clone --branch v1.1.0 https://github.com/hunght37/mkv-srt-vi.git ~/.agents/skills/mkv-srt-vi
```

## Sử dụng nhanh

```bash
# 1. Xem danh sách track, tách phụ đề tiếng Anh thường (từ chối SDH/forced) & kiểm tra đồng bộ audio
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "video.mkv" --list
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "video.mkv"
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" sync-check "video.mkv" "video.eng.srt"

# (Nếu lệch hằng số / sai FPS thì chỉnh trước khi dịch)
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shift "video.eng.srt" --offset-ms -1500 --in-place
# python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" shift "video.eng.srt" --from-fps 25 --to-fps 23.976 --in-place

# 2. Trích ảnh ngữ cảnh thông minh: lưới 4x4 + seek keyframe + manifest frames_map.json
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" \
  --smart --keyframes-only --grid 4x4 --out-dir "./temp_frames"

# 2b. Phóng cận đúng đoạn cảnh cắt nhanh (giữ nguyên lưới cũ & tự hợp nhất frames_map.json)
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "video.mkv" "video.eng.srt" 1 \
  --start-block 100 --end-block 140 --out-dir "./temp_frames"

# 3. Xuất batch gọn <= 100 block kèm cờ nghi ngờ ghép/lệch câu
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" batch-dump "video.eng.srt" \
  --batch 100 --out-dir "./batches"

# 4. Dò khoảng lặng âm thanh thật hàng loạt trong 1 lệnh (hoặc truyền file JSON)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" silences "video.mkv" \
  --ranges "00:05:10,000-00:05:14,500;00:42:00,500-00:42:05,500" --json

# 5. Lắp bản dịch JSON (hỗ trợ merge/split/rebalance + lọc nhạc/credit + cân dòng theo spec)
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" build "video.eng.srt" "ops.json" "video.vi.srt" \
  --auto-clean --auto-wrap --mkv "video.mkv" --spec "specs/Show.spec.md"

# 6. Kiểm tra bắt buộc đồng bộ toàn tập & độ dài video trước khi bàn giao
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" audit "video.vi.srt" --orig "video.eng.srt" --mkv "video.mkv"

# 7. (Tùy chọn) Xóa .eng.srt đã tách, gỡ track SDH và mux .vi.srt vào thư mục ./mux
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "." --out-dir "./mux" --dry-run
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "." --out-dir "./mux"
```

> Xem đầy đủ toàn bộ tham số, cờ lệnh, schema JSON và mã thoát tại **[references/cli.md](./references/cli.md)**.

## Cấu trúc dự án

```text
mkv-srt-vi/
├── SKILL.md                    # Quy trình 7 bước & quy tắc bắt buộc (bản gọn)
├── references/
│   └── cli.md                  # Tài liệu đầy đủ cờ lệnh, schema JSON & mã thoát
├── scripts/
│   ├── extract_frames.py       # Chụp ảnh JPEG song song, --smart, --keyframes-only, --grid, frames_map.json
│   ├── srt_tool.py             # extract-srt, sync-check, shift, inspect, batch-dump, silences, build, clean, wrap, audit
│   └── mux_vi_and_cleanup.py   # Xóa .eng.srt đã tách, gỡ track SDH và mux .vi.srt mặc định bằng mkvmerge
├── tests/
│   └── test_mkv_srt_vi.py      # 37 bài kiểm thử tự động (unittest + ffmpeg/mkvmerge thật)
├── README.md
└── .gitignore
```

## Kiểm thử

Chạy toàn bộ kiểm thử cục bộ (không cần cài thêm gói ngoài):

```bash
python -m unittest discover -s tests -v
```

Bộ test tự động bỏ qua các bài cần `ffmpeg`/`ffprobe`/`mkvmerge` thật nếu máy chưa cài; khi đã có sẵn, cả **37/37** bài test (từ chối SDH trên MKV thật, cảnh báo `start_time`, `sync-check`, `shift`, rào chắn chống lệch trong `build`, `audit --orig --mkv --strict-sync`, lưới `2x2`, giữ lưới cũ khi zoom, fallback keyframe GOP đơn, lọc credit đã dịch, wrap `≤ 42` ký tự, `batch-dump`, `silences --ranges`, nạp cụm từ từ `spec.md`, và dọn `.eng.srt` + gỡ SDH + mux `.vi.srt` mặc định) đều được kiểm chứng end-to-end.

---

<div align="center">

Phát hành tại [GitHub Releases](https://github.com/hunght37/mkv-srt-vi/releases) · Quy trình chi tiết dành cho agent: [SKILL.md](./SKILL.md)

</div>
