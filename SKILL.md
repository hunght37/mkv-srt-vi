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

### Bước 2: Tra cứu quan hệ & tuổi/vai vế nhân vật (nếu có)

Nếu chưa có file đặc tả hoặc tập có khách mời/bối cảnh mới, hãy tra Wikipedia, Fandom, IMDb, TV Tropes (hoặc thông tin người dùng gửi) để ghi rõ **tên nhân vật + tuổi ước lượng + giới tính + chức danh/quan hệ** (phân biệt rõ các nhân vật trùng họ hoặc vai na ná nhau) trước khi đối chiếu ảnh.

### Bước 3: Tách phụ đề `.srt` tiếng Anh (nếu chưa có) và trích xuất ảnh ngữ cảnh

- Nếu chưa có file `.srt` rời, tách track tiếng Anh mux sẵn bằng [srt_tool.py](./scripts/srt_tool.py):

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" extract-srt "<đường_dẫn_mkv>"
```

  - **Quy tắc cứng:** **CHỈ lấy track tiếng Anh thường (`eng`, text, không `forced`), mặc định TUYỆT ĐỐI KHÔNG lấy `SDH` / `HI` / `hearing_impaired` / `CC`.** Nếu không có track hợp lệ, script dừng báo lỗi — không tự fallback ngầm sang SDH. *(Phương án dự phòng khi `.mkv` chỉ có SDH và người dùng đồng ý: chạy `extract-srt --fallback-sdh` hoặc [sdh_to_eng.py](./scripts/sdh_to_eng.py) để tự lọc thành `.eng.srt` sạch và xóa `.sdh.srt` tạm — hoặc dùng `--cleanup-sdh --require-vi` sau khi dịch xong.)* File tách ra mặc định lưu cạnh video dạng `<tên_mkv>.eng.srt`.
  - **Chống lệch ngay từ đầu vào:** nếu `extract-srt` cảnh báo `start_time` khác 0, hoặc khi người dùng đưa file `.srt` rời (có thể khác bản release/FPS), chạy `srt_tool.py sync-check "<mkv>" "<srt>"` trước khi dịch; nếu lệch hằng số hoặc sai FPS thì chỉnh trước bằng `srt_tool.py shift`.

- Trích xuất ảnh ngữ cảnh dạng lưới bằng [extract_frames.py](./scripts/extract_frames.py) (tự kiểm tra `ffmpeg`, chạy song song, tự bỏ qua nhạc/credit, lấy frame giữa block `--sample-ratio 0.35`, gom `scenes` vào `frames_map.json`):

```bash
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "<đường_dẫn_mkv>" "<đường_dẫn_srt>" --smart --focus-pronouns --keyframes-only --grid 4x4 --out-dir "./temp_frames"
```

- `--smart --focus-pronouns` tự chụp bắt buộc sau khoảng lặng dài (`>= 1.5s`), ở **turn thứ 2 mỗi cảnh mới** (reverse-shot lộ mặt người nghe B), **và** ở block 2 người / danh xưng / gọi tên (`vocative_cue`) / thoại ngoài hình `<i>`. Dùng `--keyframes-only` chỉ cho lượt **quét tổng quan**; **tuyệt đối không dùng `--keyframes-only` để chốt mặt người nói ở cảnh cắt nhanh** — chạy tiếp `--verify-scenes` (tự tắt `--keyframes-only`, exact-seek `40%` block, `480px`, chụp kèm 2 câu mở cảnh + mọi block rủi ro, giữ nguyên lưới cũ):

```bash
python ".agents/skills/mkv-srt-vi/scripts/extract_frames.py" "<đường_dẫn_mkv>" "<đường_dẫn_srt>" --verify-scenes --out-dir "./temp_frames"
```

Chi tiết mọi cờ lệnh xem [references/cli.md](./references/cli.md).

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

Ưu tiên quy định xưng hô người dùng đã chốt; **ghi theo cặp có hướng `Speaker → Listener` + `mode` cảnh** (`default`, `public`, `private`, `flashback`, `hostile`) thay vì chỉ ghi chung chung theo từng nhân vật. Bắt buộc đặt thêm khối ```` ```pronoun-matrix ```` (JSON, xem schema tại [references/cli.md](./references/cli.md)) trong cả 3 lớp để `init-dialogue-map`, `batch-dump --strict-map` và `audit --pronouns --strict-pronouns` tự khóa chặt.
- **Nguyên tắc khóa cứng (Hard Lock):** mọi rule mặc định bị **khóa suốt mùa/toàn phim**. Mỗi nhân vật cần ghi rõ `appearance` (trang phục/tóc/kính), `aliases` và `disguises` (cải trang/tóc giả nếu có) để tránh nhận nhầm. **TUYỆT ĐỐI KHÔNG tự ý đổi đại từ giữa các cảnh/tập** trừ khi xảy ra biến cố/bước ngoặt cốt truyện rõ ràng — và bắt buộc ghi **`change_reason`** (+ `trigger_block`/`evidence`) trong ```` ```pronoun-matrix ```` lẫn mục biến chuyển của `E<YY>.spec.md`/`season.spec.md`.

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
5. **Quy trình 2 lượt cho file dài (`> 100` block) để chống nhầm vai vế & khóa cứng xưng hô:**
   - **Lượt 6A — Khởi tạo & khóa `dialogue_map.json` (chưa dịch chữ nào):** Chạy `srt_tool.py init-dialogue-map "<eng_srt>" --frames-map "./temp_frames/frames_map.json" --spec "<show>" --season-spec "<season>" --ep-spec "<ep>" --out "./dialogue_map.json"` để dựng khung đủ `100%` block thoại kèm `risks` & gợi ý `name_hits`. Dựa vào lưới `grid_*.jpg` + ảnh phóng cận `zoom_*.jpg` (chạy lại `--verify-scenes` hoặc `--verify-scenes --scene-ids S04,S11` cho mọi cảnh mơ hồ), điền `present` từng cảnh, `mode`, cặp `from → to` (`reply_from → reply_to` cho block 2 người), `offscreen: true` / `channel` nếu gọi điện/ngoài hình, `evidence` và `confidence: "high"|"medium"|"low"`. **Không được dịch khi còn block `pending`/`low`.**
   - **Lượt 6B — Dịch batch `≤ 100` block theo ranh giới cảnh:** Chạy `batch-dump --strict-map --context 5 --dialogue-map "<dialogue_map.json>" --spec "<show>" --season-spec "<season>" --ep-spec "<ep>" [--memory "<memory.json>"]` để chặn dịch sớm nếu còn block chưa xác nhận mặt người nói (kể cả dòng `multi_speaker` thiếu `reply_from`/`reply_to`), đồng thời tiêm bảng `# Character visual anchors:`, `# Active pronoun rules (LOCKED):`, 5 dòng `[CTX]` gối đầu và nhãn `<Sxx mode | A→B | xưng=... gọi=...>` ngay trên câu thoại gốc.
   - **Lượt 6C — Phản biện SubMQM (Reflect & Refine):** Sau khi `build`, chạy `srt_tool.py qc "<out_vi_srt>" --orig "<eng_srt>" --spec "<show>" --season-spec "<season>" --ep-spec "<ep>"` để bắt `MISSING_SPEAKER_LINE` (sót lượt người thứ 2), `UNDER_TRANSLATED` (dịch hụt), `UNTRANSLATED_COPY` (chép nguyên câu Anh), lệch glossary, tên lỗi gốc (`typo_map`), văn dịch cứng (*calque*), `HIGH_CPS > 22`, câu `< 833ms`, sót tiếng Anh — **chỉ đọc lại & trau chuốt đúng các block bị gắn cờ, rồi dựng lại bằng `build` và chạy lại `audit`**.

### Bước 7: Lưu file, kiểm tra đối chiếu và dọn dẹp

Dùng [srt_tool.py](./scripts/srt_tool.py) (cú pháp đầy đủ ở [references/cli.md](./references/cli.md)):

| Lệnh con | Công dụng chính |
| --- | --- |
| `extract-srt` | Tách track tiếng Anh thường từ `.mkv` (`--list` xem track; từ chối SDH/forced; cảnh báo `start_time` lệch) |
| `sync-check` | Kiểm tra lệch/trôi so với audio (`--method onset` lọc dải thoại `300–3400Hz`, hoặc `silence`) |
| `shift` | Dịch mốc thời gian (`--offset-ms`) hoặc đổi hệ số FPS (`--from-fps` / `--to-fps`) |
| `shot-cuts` | Phát hiện cú cắt camera thật (tùy chọn) để phân cảnh & snap chuẩn Netflix |
| `inspect` | Quét nhạc/credit, cặp câu cắt vụn, lệch ranh giới câu và dòng `> 42` ký tự |
| `init-dialogue-map` | Dựng khung `dialogue_map.json` đủ `100%` block thoại kèm cảnh, `risks` & gợi ý `name_hits` |
| `batch-dump` | Xuất batch `≤ 100` theo cảnh, neo nhận diện nhân vật, `[CTX]`, `--memory`, nhãn `A→B`, `--strict-map` |
| `silences` | Dò khoảng lặng âm thanh thật trong `.mkv` (đơn hoặc `--ranges` hàng loạt) |
| `build` | Ghép JSON bản dịch (`merge`/`split`/`rebalance`, `--mkv`, `--spec`, tùy chọn `--shots --snap-shots --snap-2frame`) |
| `qc` | Quét SubMQM tự động (glossary, typo gốc, calque, CPS, câu quá ngắn, sót EN) phục vụ Reflect |
| `memory-update` | Cập nhật `memory.json` (Rolling Discourse Memory / TTA) sau mỗi tập trong mùa |
| `clean` | Lọc nhạc/credit, tách dòng nhạc trộn và đánh số `1..N` |
| `wrap` | Cân dòng **Knuth–Plass DP** (bảo vệ từ ghép tiếng Việt & cụm từ `--spec`, ưu tiên *bottom-heavy*) |
| `audit` | Kiểm tra bắt buộc cuối cùng (`--orig`, `--mkv`, `--pronouns` + `--spec`/`--season-spec`/`--ep-spec`) |

1. Lưu `<tên_gốc>.vi.srt` (UTF-8, CRLF, không BOM) **cùng thư mục với file `.srt` gốc**.
2. Chạy kiểm tra bắt buộc (đối chiếu đồng bộ toàn tập, độ dài video & xưng hô theo ma trận; chỉ bỏ `--strict-sync` nếu cố ý dịch lệch/lọc khác chuẩn):

```bash
python ".agents/skills/mkv-srt-vi/scripts/srt_tool.py" audit "<out_vi_srt>" --orig "<eng_srt>" --mkv "<mkv>" --strict-sync --pronouns "<dialogue_map.json>" --spec "<show.spec.md>" --season-spec "<season.spec.md>" --ep-spec "<E<YY>.spec.md>" --strict-pronouns
```

   Xác nhận: số thứ tự `1..N`, `start < end` không chồng lấn, độ phủ `100%` block thoại gốc (không sót/lệch/trôi timeline, không vượt độ dài `.mkv`), `100%` độ phủ `dialogue_map`, `0` block `low`/`pending`, `0` nhân vật lạ hoặc sai `present`, `0` đại từ cấm / ngoài hệ đã khóa (`allow-list`), `0` trôi xưng hô xuyên cảnh (mọi thay đổi đều có `change_reason`), không sót `♪`/credit, thẻ `<i>` cân đối, mọi dòng `≤ 42` ký tự, không ngắt dòng thừa, không sót câu tiếng Anh ngoài tên riêng/thuật ngữ chủ đích.
3. Cập nhật **`S<XX>/E<YY>.spec.md`** (thống kê `EN → VI`, kết quả `audit`, khách mời, mốc đổi quan hệ và tóm tắt ngắn nối tập sau); với phim bộ, chạy thêm `srt_tool.py memory-update "specs/<TênPhim>/memory.json" --summary "..." --vi-srt "<out_vi_srt>" --orig "<eng_srt>" --dialogue-map "<dialogue_map.json>"` để nối mạch sang tập sau; chỉ đồng bộ các thay đổi **dài hạn** lên `S<XX>/season.spec.md` hoặc `show.spec.md` (phim lẻ cập nhật `movie.spec.md`).
4. Xóa thư mục tạm `temp_frames/` (và mọi file `.sdh.srt` tạm nếu đã dùng fallback SDH: `sdh_to_eng.py --cleanup-sdh --require-vi`) sau khi đã xác nhận file `.vi.srt` hoàn chỉnh.
5. **Bắt buộc mặc định — mux phụ đề tiếng Việt vào `.mkv` ngay sau khi `audit` đạt** (dùng [mux_vi_and_cleanup.py](./scripts/mux_vi_and_cleanup.py), cần `mkvmerge`): gỡ track `SDH`, giữ sub Anh thường (tắt mặc định), gắn `.vi.srt` (`vie`, mặc định) vào file `.mkv` mới trong `<thư_mục_chứa_mkv>/mux` (không ghi đè `.mkv` gốc), và chỉ xóa `.eng.srt` sau khi mux + kiểm tra không còn SDH đạt; khi chỉ vừa dịch xong 1 tập thì truyền `--glob "<tên_file.mkv>"` để tránh mux lại tập khác. *(Chỉ bỏ qua khi người dùng yêu cầu rõ; nếu máy thiếu `mkvmerge`, giữ nguyên `.vi.srt` và báo rõ lệnh cài cho người dùng.)*

```bash
python ".agents/skills/mkv-srt-vi/scripts/mux_vi_and_cleanup.py" --src-dir "<thư_mục_chứa_mkv>" --out-dir "<thư_mục_chứa_mkv>/mux" --glob "<tên_file.mkv>"
```

## Lỗi thường gặp cần tránh

- **Chỉ xem `--keyframes-only` rồi dịch luôn:** cảnh cắt nhanh dễ lệch người nói → bắt buộc chạy `--verify-scenes` cho mọi cảnh rủi ro trước khi khóa `dialogue_map.json`.
- **Sửa tay `.vi.srt` sau `qc` mà không chạy lại `audit`:** dễ phá `≤ 42` ký tự, thẻ `<i>` hoặc đánh số `1..N` → luôn sửa trong JSON rồi chạy lại `build` + `audit`.
- **Bỏ trống/`null` block thoại hoặc sót dòng người thứ 2:** `build` tự chặn `null`/`""` ở block thoại (chỉ miễn nhạc/credit hoặc `--allow-empty`); kiểm tra thêm `MISSING_SPEAKER_LINE`, `UNDER_TRANSLATED`, `UNTRANSLATED_COPY` ở `qc` + `audit --orig --strict-sync`.
- **Quên mux hoặc xóa `.eng.srt` trước khi mux:** luôn gọi `mux_vi_and_cleanup.py` cuối quy trình (script tự chỉ xóa `.eng.srt` sau khi mux & xác minh đạt).
