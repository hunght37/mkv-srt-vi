---
name: mkv-srt-vi
description: >-
  Use when translating an English .srt subtitle file (or an .mkv containing an
  embedded non-SDH English text subtitle track) into natural Vietnamese using
  .mkv video frames for visual context (speaker identity, gender, age, hierarchy,
  setting, expressions) without Whisper or audio transcription. Kích hoạt khi
  dịch phụ đề .srt tiếng Anh sang tiếng Việt kết hợp file .mkv (hoặc tự tách
  track eng không-SDH từ .mkv).
---

# Dịch phụ đề `.srt` Anh → Việt có ngữ cảnh hình ảnh (`.mkv`)

Skill này dùng ảnh trích xuất trực tiếp từ `.mkv` để xác định ngữ cảnh giao tiếp (người nói, giới tính, tuổi tác, vai vế, biểu cảm, bối cảnh) rồi dịch `.srt` tiếng Anh sang tiếng Việt tự nhiên. Không dùng Whisper, không tách âm thanh.

- **Khi dùng:** người dùng đưa `.mkv` kèm `.srt` tiếng Anh, hoặc chỉ đưa `.mkv` có mux sẵn track tiếng Anh thường (non-SDH).
- **Không dùng:** khi `.mkv` chỉ có SDH / ảnh PGS hoặc khi chỉ dịch thuần văn bản không có video.
- **Tài liệu đầy đủ các cờ lệnh CLI:** [references/cli.md](./references/cli.md).

## Quy trình bắt buộc (7 bước)

### Bước 1: Nạp hoặc chuẩn bị bộ đặc tả phân cấp (phim → mùa → tập)

Không áp dụng cứng quy tắc phim này cho phim khác và không ghi quy tắc riêng của một phim vào `SKILL.md`. Mỗi phim **bắt buộc** có đặc tả riêng; với phim bộ, **mỗi mùa và mỗi tập** cũng phải có file đặc tả riêng theo cây thư mục:

```text
specs/<TênPhim>/
├── show.spec.md            # Toàn phim (dàn chính, văn phong, thuật ngữ gốc)
└── S<XX>/
    ├── season.spec.md      # Riêng từng mùa (tuyến truyện, nhân vật định kỳ, mốc chuyển đổi)
    └── E<YY>.spec.md       # Riêng từng tập (khách mời, xưng hô chốt theo ảnh, audit, tóm tắt nối tập)
```

*(Phim lẻ: `specs/<TênPhim>/movie.spec.md`. Thứ tự ưu tiên: `E<YY>.spec.md` → `season.spec.md` → `show.spec.md`.)*

- Bỏ phần số tập để xác định `<TênPhim>`, `<SXX>`, `<EYY>` (nếu là phim lẻ thì chỉ `<TênPhim>`).
- **Nếu đã có:** đọc đầy đủ cả 3 lớp (`show.spec.md`, `S<XX>/season.spec.md`, `S<XX>/E<YY>.spec.md`) và tuân thủ tuyệt đối xưng hô, điều kiện chuyển đổi, thuật ngữ đã khóa. *(Nếu chỉ có file phẳng cũ `specs/<TênPhim>.spec.md`, đọc để tham chiếu nhưng vẫn lập `season.spec.md`/`E<YY>.spec.md` riêng cho mùa/tập đang dịch.)*
- **Nếu chưa có:** tiếp tục Bước 2–5 để tạo đủ các lớp còn thiếu trước khi dịch câu đầu tiên.

### Bước 2: Tra cứu quan hệ nhân vật (nếu có)

Nếu chưa có file đặc tả hoặc tập có nhân vật/bối cảnh mới, và người dùng đưa tên phim/tập phim hoặc link Fandom, Wikipedia, IMDb, TV Tropes, hãy đọc mục *Characters / Relationships* để nắm vai vế và sắc thái nhân vật.

### Bước 3: Tách phụ đề `.srt` tiếng Anh (nếu chưa có) và trích xuất ảnh ngữ cảnh

- Nếu chưa có file `.srt` rời, tách track tiếng Anh mux sẵn bằng [srt_tool.py](./scripts/srt_tool.py):

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "<đường_dẫn_mkv>"
```

  - **Quy tắc cứng:** **CHỈ lấy track tiếng Anh thường (`eng`, text, không `forced`), TUYỆT ĐỐI KHÔNG lấy `SDH` / `HI` / `hearing_impaired` / `CC`.** Nếu không có track hợp lệ, script dừng với lỗi — không tự fallback sang SDH; báo lại người dùng. File tách ra mặc định lưu cạnh video dạng `<tên_mkv>.eng.srt`.
  - **Chống lệch ngay từ đầu vào:** nếu `extract-srt` cảnh báo `start_time` khác 0, hoặc khi người dùng đưa file `.srt` rời (có thể khác bản release/FPS), chạy `srt_tool.py sync-check "<mkv>" "<srt>"` trước khi dịch; nếu lệch hằng số hoặc sai FPS thì chỉnh trước bằng `srt_tool.py shift`.

- Trích xuất ảnh ngữ cảnh dạng lưới bằng [extract_frames.py](./scripts/extract_frames.py) (tự kiểm tra `ffmpeg`, chạy song song, tự bỏ qua block nhạc/credit, gắn nhãn `#block HH:MM:SS`, xuất `frames_map.json`):

```bash
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "<đường_dẫn_mkv>" "<đường_dẫn_srt>" --smart --keyframes-only --grid 4x4 --out-dir "./temp_frames"
```

- `--smart` tự chụp bắt buộc ngay sau khoảng lặng dài (`>= 1.5s`) và nới thưa khi thoại dày (`dense=5`); `--keyframes-only` seek nhanh hơn trên MKV nặng (`2–3 GB`). Cảnh cần xem đúng khung hình hoặc chuyển cảnh sát nhau: chạy phóng cận với `step=1 --start-block <A> --end-block <B>` (không dùng `--keyframes-only`; script tự giữ nguyên ảnh lưới cũ và hợp nhất `frames_map.json`). Chi tiết mọi cờ lệnh xem [references/cli.md](./references/cli.md).

### Bước 4: Xem ảnh ngữ cảnh theo số thứ tự block

Mở `temp_frames/frames_map.json` để tra đúng các ảnh lưới `grid_XXXX_YYYY.jpg` thuộc batch đang dịch (hoặc `frame_XXXX.jpg`), rồi quan sát để xác định:
- Ai đang nói / nghe (tránh nhầm người nói ngoài khung hình).
- Giới tính, tuổi ước lượng, trang phục/nghề nghiệp, vị thế xã hội.
- Quan hệ/vai vế (cấp trên–cấp dưới, gia đình, bạn bè, người lạ, đối đầu).
- Thái độ, biểu cảm và bối cảnh không gian.

Nếu ô rơi đúng lúc chuyển cảnh hoặc mờ/tối, kiểm tra ô lân cận hoặc trích lại đoạn đó với `step=1 --start-block <A> --end-block <B>`.

### Bước 5: Lập / cập nhật đặc tả 3 lớp và khóa cứng bảng xưng hô

Kết hợp đặc tả hiện có, dữ liệu quan hệ vừa tra cứu, ảnh `.mkv` và thoại `.srt` để **tạo hoặc cập nhật đủ 3 lớp** trước khi dịch câu đầu tiên (hoặc `movie.spec.md` cho phim lẻ):
- **`show.spec.md` (toàn phim):** thông tin chung, thể loại, sắc thái hội thoại, bảng xưng hô khóa cứng của dàn nhân vật chính, thuật ngữ & tên riêng gốc xuyên suốt.
- **`S<XX>/season.spec.md` (riêng từng mùa):** bối cảnh/arc của mùa, nhân vật định kỳ của mùa, mốc chuyển đổi xưng hô & thuật ngữ mới trong mùa, bảng tiến độ các tập của mùa.
- **`S<XX>/E<YY>.spec.md` (riêng từng tập):** nhân vật khách mời (mô tả từ hình ảnh & xưng hô), điều kiện chuyển đổi cục bộ trong tập (kèm số block/mốc), thuật ngữ mới riêng tập đó.

Mẫu bảng xưng hô đã khóa (dùng chung cho cả 3 lớp):

| Nhân vật (mô tả từ hình ảnh) | Quan hệ / vai vế | Tự xưng | Gọi đối phương | Sắc thái / điều kiện chuyển đổi |
| --- | --- | --- | --- | --- |
| *(VD: Nam ~40 tuổi, mặc vest)* | *Đồng nghiệp / đối tác* | *tôi* | *cô* | *Giữ khoảng cách chuyên nghiệp* |

Ưu tiên quy định xưng hô người dùng đã chốt; giữ nhất quán xuyên suốt file và không tự ý đổi đại từ khi không có lý do ngữ cảnh.

### Bước 6: Dịch theo quy tắc bắt buộc

1. **Lọc bỏ nhạc nền và credit phụ đề (không dịch):**
   - Xóa block nhạc thuần (`<i>♪ Three things I pray ♪</i>`, `♪ ♪`, các dòng có `♪`) và credit phụ đề (`Captioning sponsored by ...`, `Captioned by ...`, `Media Access Group at WGBH`, `access.wgbh.org`, `Subtitles by ...`).
   - Block hỗn hợp thoại + nhạc (VD `- Sure.\n- <i>♪ Day by day ♪</i>`): chỉ xóa dòng nhạc và bỏ `- ` thừa nếu còn 1 câu thoại.
   - Giữ số thứ tự gốc trong lúc đối chiếu ảnh; chỉ xóa, ghép, tách và đánh số lại khi xuất `.vi.srt`.
2. **Ghép câu cắt vụn, tách block đa câu quá dài, chỉnh timeline và đánh số `1..N`:**
   - **Ghép:** 2+ block ngắn liền kề bị cắt dở cùng câu, **cùng người nói**, khoảng nghỉ ngắn (`≤ 0.6s`, tránh ghép qua cảnh nghỉ `> 1.5s`), sau ghép `≤ 2` dòng, `≤ 42` ký tự/dòng, tổng `≤ 6–7s` → lấy `start` block đầu, `end` block cuối.
   - **Tách:** block chứa `≥ 2` câu hoàn chỉnh quá dài (`> ~60–65` ký tự hoặc có dòng `> 42` ký tự) → tách ở ranh giới `.` / `?` / `!`.
   - **Tái cân bằng:** block trước cắt lửng (chưa kết thúc câu / `...` / `,`) còn block sau dính đuôi câu trước + câu mới → kéo phần đuôi lên block trước để mỗi block trọn 1 câu.
   - **Timeline chống lệch:** không sửa tay timestamp hàng loạt; lắp qua `srt_tool.py build --mkv "<mkv>"` để giữ đúng mốc gốc, tự dò `silencedetect` khi tách/dời câu, chặn ghép nhảy cóc qua block thoại khác, chặn `times` vượt biên block gốc và chặn chồng lấn đầu ra. *(Khi chia tỷ lệ ký tự, chừa khe hở ~`50–150ms` và luôn đảm bảo `start < end`.)*
   - Không ghép lời 2 nhân vật khác nhau; giữ dòng trống ngăn cách; sau khi xóa/ghép/tách phải **đánh lại số thứ tự liên tục `1..N`**.
   - *Ví dụ ghép (`0.17s`):* `12 (01:02,100-->01:04,200)` `"Tôi định ký hợp đồng,\nnhưng sếp bảo"` + `13 (01:04,370-->01:05,900)` `"chờ đến thứ Hai."` → `12 (01:02,100-->01:05,900)` `"Tôi định ký hợp đồng, nhưng sếp bảo chờ đến thứ Hai."` (2 dòng `≤ 42`).
   - *Ví dụ tách:* `80 (05:10,000-->05:14,200)` `"Họ đang truy lùng tôi,\ntôi cần ai đó ngay lúc này. Tôi cần luật sư."` → `80 (05:10,000-->05:12,600)` `"Họ đang truy lùng tôi,\ntôi cần ai đó ngay lúc này."` + `81 (05:12,750-->05:14,200)` `"Tôi cần luật sư."`
   - *Ví dụ tái cân bằng:* `40 (02:10,000-->02:11,500)` `"Có thể lấy giúp tôi cái..."` + `41 (02:11,700-->02:15,500)` `"túi hồ sơ kia không? Trễ họp mất rồi."` → `40 (02:10,000-->02:13,100)` `"Có thể lấy giúp tôi cái\ntúi hồ sơ kia không?"` + `41 (02:13,250-->02:15,500)` `"Trễ họp mất rồi."`
3. **Văn phong phụ đề:** ngắn gọn, đủ ý, tự nhiên như lời nói thực tế; tránh word-by-word. Câu vừa `1` dòng (**`≤ 42` ký tự hiển thị**) thì **để gọn 1 dòng**; dài hơn `42` ký tự mới xuống dòng cân đối (tối đa `2` dòng, ngắt đúng cụm nghĩa).
4. **Tên riêng & thuật ngữ:** giữ nguyên tên riêng, địa danh, mật danh, thuật ngữ đặc thù chưa có bản dịch Việt phổ biến.
5. **Chia batch (`> 100` block):** dịch tối đa **100 block/batch** kèm đúng ảnh `grid_*.jpg` (hoặc `frame_XXXX.jpg`) thuộc phạm vi batch đó; luôn mang theo **bảng xưng hô đã khóa** và **tóm tắt ngắn batch trước**.

### Bước 7: Lưu file, kiểm tra đối chiếu và dọn dẹp

Dùng [srt_tool.py](./scripts/srt_tool.py) (cú pháp đầy đủ ở [references/cli.md](./references/cli.md)):

| Lệnh con | Công dụng chính |
| --- | --- |
| `extract-srt` | Tách track tiếng Anh thường từ `.mkv` (`--list` xem track; từ chối SDH/forced; cảnh báo `start_time` lệch) |
| `sync-check` | Kiểm tra nhanh `.srt` có bị lệch hằng số / trôi FPS so với audio trong `.mkv` |
| `shift` | Dịch mốc thời gian (`--offset-ms`) hoặc đổi hệ số FPS (`--from-fps` / `--to-fps`) |
| `inspect` | Quét nhạc/credit, cặp câu cắt vụn, lệch ranh giới câu và dòng `> 42` ký tự |
| `batch-dump` | Xuất phụ đề gọn theo batch `≤ 100` block kèm cờ `merge_next` / `dangling_next` |
| `silences` | Dò khoảng lặng âm thanh thật trong `.mkv` (đơn hoặc `--ranges` hàng loạt) |
| `build` | Ghép JSON bản dịch đúng mốc gốc (`merge`/`split`/`rebalance`, `--mkv`, `--spec`, chống lệch/chồng lấn) |
| `clean` | Lọc nhạc/credit, tách dòng nhạc trộn và đánh số `1..N` |
| `wrap` | Gộp câu ngắn `≤ 42` ký tự về 1 dòng và cân lại dòng dài (hỗ trợ `--spec`/`--terms`) |
| `audit` | Kiểm tra bắt buộc cuối cùng (chạy kèm `--orig "<eng_srt>" --mkv "<mkv>"`) |

1. Lưu `<tên_gốc>.vi.srt` (UTF-8, CRLF, không BOM) **cùng thư mục với file `.srt` gốc**.
2. Chạy kiểm tra bắt buộc (đối chiếu đồng bộ toàn tập & độ dài video, không chỉ block đầu/cuối):

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" audit "<out_vi_srt>" --orig "<eng_srt>" --mkv "<mkv>"
```

   Xác nhận: số thứ tự `1..N`, `start < end` không chồng lấn, độ phủ `100%` block thoại gốc (không sót/lệch/trôi timeline, không vượt độ dài `.mkv`), không sót `♪`/credit, thẻ `<i>` cân đối, mọi dòng `≤ 42` ký tự, không ngắt dòng thừa, không sót câu tiếng Anh ngoài tên riêng/thuật ngữ chủ đích.
3. Cập nhật **`S<XX>/E<YY>.spec.md`** (thống kê `EN → VI`, kết quả `audit`, khách mời, mốc đổi quan hệ và tóm tắt ngắn nối tập sau); chỉ đồng bộ các thay đổi **dài hạn** lên `S<XX>/season.spec.md` hoặc `show.spec.md` (phim lẻ cập nhật `movie.spec.md`).
4. Xóa thư mục tạm `temp_frames/` sau khi đã xác nhận file `.vi.srt` hoàn chỉnh.
5. *(Tùy chọn, cần `mkvmerge`)* Dọn `.eng.srt` đã tách, gỡ track `SDH` và mux `.vi.srt` (`vie`, mặc định) thành file `.mkv` mới bằng [mux_vi_and_cleanup.py](./scripts/mux_vi_and_cleanup.py):

```bash
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "<thư_mục_chứa_mkv>" --out-dir "<thư_mục_xuất>"
```
