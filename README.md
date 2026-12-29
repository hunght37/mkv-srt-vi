# mkv-srt-vi

Skill dịch phụ đề `.srt` tiếng Anh sang tiếng Việt tự nhiên kết hợp **ngữ cảnh hình ảnh trích xuất từ file `.mkv`** (không dùng Whisper, không phiên âm audio).

## Tính năng chính

- **Tự tách phụ đề mux sẵn (`extract-srt`)**: Chỉ chọn track tiếng Anh thường dạng text (`eng`, non-SDH), **tuyệt đối không lấy bản `SDH` / `HI` / `CC` / `forced`**.
- **Trích xuất ảnh ngữ cảnh (`extract_frames.py`)**: Dùng `ffmpeg` chụp ảnh JPEG nhẹ theo bước nhảy block thoại (`step`, mặc định `3`) để xác định người nói, giới tính, tuổi tác, vai vế, biểu cảm và bối cảnh.
- **Đặc tả riêng cho từng bộ phim (`specs/<tên_phim>.spec.md`)**: Tách biệt hoàn toàn quy tắc xưng hô, thuật ngữ và lịch sử cập nhật theo từng phim/series.
- **Chuẩn hóa phụ đề (`srt_tool.py`)**:
  - Tự động loại bỏ lời bài hát/ký hiệu nhạc nền (`♪`) và credit phụ đề (`Captioning sponsored by`, `Captioned by`, `Media Access Group at WGBH`, `Subtitles by`...).
  - Ghép các block ngắn bị cắt dở cùng người nói, tái cân bằng ranh giới câu giữa 2 block liền kề, tách block đa câu quá dài kèm dò khoảng lặng âm thanh thật (`silences`).
  - Giới hạn `≤ 42` ký tự/dòng, không ngắt dòng thừa với câu ngắn, đánh số lại liên tục `1..N`, kiểm tra bắt buộc bằng `audit`.

## Yêu cầu

- **Python 3.10+** (chỉ dùng thư viện chuẩn, không cần `pip install`)
- **`ffmpeg` & `ffprobe`** đã có trong `PATH`
  - Windows: `winget install Gyan.FFmpeg`
  - macOS: `brew install ffmpeg`
  - Ubuntu/Debian: `sudo apt update && sudo apt install -y ffmpeg`

## Cấu trúc

```text
mkv-srt-vi/
├── SKILL.md                    # Quy trình 7 bước và toàn bộ quy tắc dịch
├── scripts/
│   ├── extract_frames.py       # Chụp ảnh JPEG ngữ cảnh từ .mkv theo .srt
│   └── srt_tool.py             # extract-srt, inspect, silences, build, clean, wrap, audit
├── README.md
└── .gitignore
```

## Cài đặt làm skill

Chép (hoặc `git clone`) vào thư mục skills của dự án:

```bash
git clone https://github.com/hunght37/mkv-srt-vi.git .agents/skills/mkv-srt-vi
```

Hoặc cài dùng chung (global):

```bash
git clone https://github.com/hunght37/mkv-srt-vi.git ~/.agents/skills/mkv-srt-vi
```

## Sử dụng nhanh các script

```powershell
# 1. Xem danh sách track phụ đề trong .mkv
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" extract-srt "video.mkv" --list

# 2. Tách track tiếng Anh thường (từ chối SDH/forced)
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" extract-srt "video.mkv"

# 3. Trích xuất ảnh ngữ cảnh (mặc định step=3)
python ".agents\skills\mkv-srt-vi\scripts\extract_frames.py" "video.mkv" "video.eng.srt" 3

# 4. Quét nhạc/credit, cặp câu bị cắt vụn, lệch ranh giới câu và dòng > 42 ký tự
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" inspect "video.eng.srt"

# 5. Dò khoảng lặng âm thanh thật để tách/dời ranh giới câu
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" silences "video.mkv" 00:42:00,500 00:42:05,500

# 6. Ghép bản dịch JSON vào đúng timestamp gốc (lọc nhạc/credit + cân dòng)
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" build "video.eng.srt" "translations.json" "video.vi.srt" --auto-clean --auto-wrap

# 7. Kiểm tra bắt buộc file .vi.srt đầu ra
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" audit "video.vi.srt" --orig "video.eng.srt"
```
