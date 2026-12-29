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

Skill này dùng hình ảnh trích xuất trực tiếp từ file `.mkv` để xác định ngữ cảnh giao tiếp (ai đang nói, giới tính, tuổi tác, vai vế, biểu cảm, bối cảnh) rồi dịch file `.srt` tiếng Anh có sẵn sang tiếng Việt tự nhiên. Không dùng Whisper và không tách âm thanh.

## Khi nào dùng

- Người dùng cung cấp file video `.mkv` kèm file `.srt` tiếng Anh, **hoặc** chỉ cung cấp `.mkv` có mux sẵn track phụ đề tiếng Anh thường (không-SDH).
- Cần giữ xưng hô tiếng Việt chính xác và nhất quán theo nhân vật, vai vế, sắc thái biểu cảm.
- Không dùng khi file `.mkv` không có track phụ đề tiếng Anh dạng text (ví dụ chỉ có SDH/ảnh PGS) hoặc khi chỉ cần dịch thuần văn bản không có file video.

## Quy trình bắt buộc

Thực hiện đúng thứ tự 7 bước sau mỗi khi người dùng đưa file `.mkv` (và `.srt` nếu có):

### Bước 1: Nạp hoặc chuẩn bị file đặc tả riêng của bộ phim

Mỗi bộ phim/series có đặc thù xưng hô, bối cảnh và thuật ngữ riêng — không áp dụng cứng quy tắc của phim này cho phim khác và không ghi quy tắc riêng của một phim vào `SKILL.md`.

- Xác định tên bộ phim (bỏ phần số tập như `S01E01`, `Ep01`...) và kiểm tra xem đã có file đặc tả riêng `specs/<tên_phim>.spec.md` trong thư mục làm việc hiện tại hoặc thư mục chứa video/`.srt` chưa.
- **Nếu đã có:** đọc toàn bộ file đặc tả trước khi dịch và tuân thủ tuyệt đối các quy tắc xưng hô, điều kiện chuyển đổi xưng hô, thuật ngữ và lưu ý riêng đã khóa trong đó.
- **Nếu chưa có** (tập đầu tiên hoặc phim lẻ): tiếp tục Bước 2–5 để tạo mới file `specs/<tên_phim>.spec.md` cho riêng bộ phim này.

### Bước 2: Tra cứu quan hệ nhân vật (nếu có)

- Nếu chưa có file đặc tả hoặc tập này có nhân vật/bối cảnh mới, và người dùng cung cấp tên phim/tập phim hoặc link từ Fandom (`fandom.com`), Wikipedia, IMDb, hay TV Tropes (`tvtropes.org`), hãy đọc thông tin nhân vật và mục *Relationships / Characters* để nắm rõ vai vế, mối quan hệ và sắc thái tính cách từng người.

### Bước 3: Tách phụ đề `.srt` tiếng Anh (nếu chưa có) và trích xuất ảnh ngữ cảnh

- Nếu người dùng **chưa đưa file `.srt` rời**, tự tách track phụ đề tiếng Anh mux sẵn bằng [srt_tool.py](./scripts/srt_tool.py):

```powershell
python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" extract-srt "<đường_dẫn_mkv>"
```

  - **Quy tắc bắt buộc:** **CHỈ lấy track tiếng Anh thường (`eng`, dạng text, không `forced`), TUYỆT ĐỐI KHÔNG lấy bản `SDH` / `HI` / `hearing_impaired` / `CC`.** Nếu `.mkv` không có track `eng` thường, script sẽ báo lỗi kèm danh sách track và dừng — không tự fallback sang SDH; hãy báo lại cho người dùng.
  - File `.srt` tách ra mặc định lưu cạnh video dạng `<tên_mkv>.eng.srt`.

- Sau đó chạy script [extract_frames.py](./scripts/extract_frames.py) — mặc định dùng chế độ lưới `--grid 4x4` (ghép 16 frame có gắn nhãn `#block` & timestamp vào 1 ảnh để nhanh hơn và tiết kiệm mạnh token; tự bỏ qua block nhạc/credit):

```powershell
python ".agents\skills\mkv-srt-vi\scripts\extract_frames.py" "<đường_dẫn_mkv>" "<đường_dẫn_srt>" 3 --grid 4x4 --out-dir "./temp_frames"
```

*(Các cờ hữu ích khác: `--workers N` để chỉnh số tiến trình ffmpeg song song, `--width 640` nếu muốn ảnh lẻ không ghép lưới, `--start-block A --end-block B` với `step=1` để phóng cận đúng đoạn chuyển cảnh nhanh, `--keep-frames` để giữ lại frame lẻ, `--keep-non-dialogue` nếu không muốn bỏ qua block nhạc/credit.)*

- Script kiểm tra `ffmpeg` trước khi chạy; nếu máy chưa cài, hiển thị rõ lệnh cài và dừng.
- Luôn đặt đường dẫn trong dấu ngoặc kép để xử lý an toàn khoảng trắng và ký tự tiếng Việt.
- Khi dùng `--grid 4x4`, ảnh được lưu dạng `./temp_frames/grid_XXXX_YYYY.jpg` (nhãn `#XXXX HH:MM:SS` gắn trực tiếp lên từng ô); khi không dùng `--grid`, ảnh lưu dạng `./temp_frames/frame_XXXX.jpg`.
- Nếu cảnh chuyển nhanh, thoại cắt liên tục hoặc có nhiều nhân vật mới xuất hiện, chủ động giảm `step` xuống `1` hoặc `2` (kèm `--start-block` / `--end-block` để khỏi trích xuất lại cả tập).

### Bước 4: Xem ảnh ngữ cảnh theo số thứ tự block

Mở và quan sát các ảnh lưới `temp_frames/grid_XXXX_YYYY.jpg` (hoặc `frame_XXXX.jpg` nếu không dùng `--grid`) tương ứng với các block thoại đang xử lý để xác định:

- Ai đang nói và ai đang nghe (tránh nhầm người nói ngoài khung hình).
- Giới tính, độ tuổi ước lượng, trang phục/nghề nghiệp, vị thế xã hội.
- Quan hệ/vai vế giữa các nhân vật (cấp trên–cấp dưới, gia đình, bạn bè, người lạ, đối đầu).
- Thái độ, cảm xúc, biểu cảm khuôn mặt và bối cảnh không gian (trang trọng, đời thường, khẩn cấp, mỉa mai).

Nếu một ô rơi đúng lúc chuyển cảnh hoặc bị mờ/tối, kiểm tra ô lân cận hoặc chạy lại Bước 3 với `step=1 --start-block <A> --end-block <B>`.

### Bước 5: Lập / cập nhật file đặc tả riêng và khóa cứng bảng xưng hô

Trước khi dịch câu thoại đầu tiên, kết hợp file đặc tả hiện có (nếu có), dữ liệu quan hệ nhân vật vừa tra cứu, hình ảnh từ file `.mkv` và lời thoại `.srt` để **tạo mới hoặc cập nhật file đặc tả riêng** tại `specs/<tên_phim>.spec.md` (cùng workspace/thư mục phim), rồi **khóa cứng** bảng xưng hô cho tập đang dịch.

File đặc tả riêng của mỗi bộ phim cần có:

- **Thông tin chung:** tên phim, thể loại, bối cảnh, sắc thái hội thoại.
- **Bảng xưng hô đã khóa** (ghi rõ điều kiện chuyển đổi nếu có, ví dụ chỉ đổi cách xưng hô khi hai nhân vật thực sự thay đổi quan hệ trong cốt truyện):

| Nhân vật (mô tả từ hình ảnh) | Quan hệ / vai vế | Tự xưng | Gọi đối phương | Sắc thái / điều kiện chuyển đổi |
| --- | --- | --- | --- | --- |
| *(VD: Nam ~40 tuổi, mặc vest)* | *Đồng nghiệp / đối tác* | *tôi* | *cô* | *Giữ khoảng cách chuyên nghiệp* |

- **Thuật ngữ, tên riêng & quy ước dịch riêng** của bộ phim (tên tổ chức, địa danh, thuật ngữ chuyên ngành, biệt danh, chơi chữ).
- **Lịch sử cập nhật theo tập:** ghi rõ từ tập nào/block nào xuất hiện nhân vật mới hoặc mốc thay đổi quan hệ.

Quy tắc khóa:
- Ưu tiên tuân thủ quy định xưng hô mà người dùng đã chốt trong file đặc tả của bộ phim đó.
- Giữ nhất quán bảng xưng hô xuyên suốt file (chỉ cập nhật khi có **nhân vật mới** xuất hiện hoặc bối cảnh quan hệ thay đổi rõ ràng, và ghi rõ từ tập/block nào).
- Không tự ý đổi đại từ xưng hô giữa các đoạn thoại nếu không có lý do ngữ cảnh từ hình ảnh/cốt truyện.

### Bước 6: Dịch theo quy tắc bắt buộc

1. **Lọc bỏ lời bài hát, nhạc nền và credit phụ đề (không dịch):**
   - Tự động xóa các block chỉ chứa lời bài hát hoặc ký hiệu âm nhạc (ví dụ: `<i>♪ Three things I pray ♪</i>`, `♪ ♪`, các dòng có ký hiệu `♪`). Không dịch những dòng này.
   - Tự động xóa các block ghi nguồn/tài trợ tạo phụ đề (captioning credits), ví dụ: `Captioning sponsored by ...` (như `CBS`), `Captioned by ...` (như `Media Access Group at WGBH`, `access.wgbh.org`), `Subtitles by ...`. Không dịch những block này.
   - Nếu một block vừa có lời thoại vừa có dòng nhạc (ví dụ: `- Sure.\n- <i>♪ Day by day ♪</i>`), chỉ xóa dòng nhạc (và bỏ dấu `- ` thừa nếu chỉ còn 1 câu thoại), giữ nguyên lời thoại và timestamp của block.
   - Trong lúc xem ảnh và đối chiếu (Bước 3–5), vẫn giữ số thứ tự gốc để khớp với tên file `temp_frames/frame_XXXX.jpg`; chỉ xóa, ghép câu, chỉnh timeline và đánh lại số thứ tự khi lắp file `.vi.srt` đầu ra.
2. **Gộp câu cắt vụn, tách block đa câu quá dài, chỉnh timeline và đánh lại số thứ tự:**
   - **Tự động ghép** 2 (hoặc các) block ngắn liên tiếp bị cắt dở **cùng một câu** khi thỏa mãn: **cùng một người nói**, khoảng nghỉ giữa hai block ngắn (thường `≤ 0.6s`, không qua cảnh chuyển dài), và câu sau khi ghép gọn gàng, dễ đọc (`≤ 2` dòng, **`≤ 42` ký tự/dòng**, tổng thời lượng `≤ 6–7s`).
   - **Tự động tách** block chứa **2 câu hoàn chỉnh trở lên** khi để chung bị quá dài (ví dụ tổng `> ~60–65` ký tự hoặc có dòng `> 42` ký tự): tách riêng từng câu thành các block độc lập ở ranh giới `.` / `?` / `!` để **câu nào ra câu đấy**, không nhồi nhét.
   - **Tái cân bằng ranh giới câu giữa 2 block liền kề:** nếu block trước bị **cắt lửng giữa câu** (không có `.`/`?`/`!` kết thúc, hoặc kết thúc bằng `...`/`,`) còn block sau chứa **phần đuôi của câu trước dính liền với một câu mới**, hãy **kéo phần đuôi đó lên ghép vào block trước** để mỗi block trọn vẹn đúng 1 câu hoàn chỉnh (không để câu 1 rớt mảnh sang block câu 2).
   - **Điều chỉnh timeline khi ghép hoặc tách:**
     - Khi **ghép**: lấy `start_time` của block đầu và `end_time` của block cuối.
     - Khi **tách hoặc dời ranh giới câu**: chia thời lượng theo **khoảng lặng âm thanh thực tế** (nếu kiểm tra được từ `.mkv`, ví dụ `ffmpeg silencedetect`) hoặc chia tỷ lệ theo độ dài ký tự từng câu (chừa khe hở nhỏ ~`50–150ms` giữa hai block để không chồng lấn). Luôn đảm bảo `start < end` và không chồng lấn timestamp với block liền kề.
   - **Không ghép** lời thoại của hai nhân vật khác nhau; không tách vụn một câu đơn đang vừa vặn; không bỏ sót nội dung thoại.
   - Giữ nguyên timestamp của các block không ghép/tách và giữ dòng trống ngăn cách giữa các block.
   - Sau khi xóa block nhạc/credit, ghép câu và/hoặc tách block quá dài: **đánh lại số thứ tự toàn bộ các block còn lại liên tục từ `1` đến `N`** (không để hổng số). *(Nếu không xóa, ghép hay tách block nào thì giữ nguyên số thứ tự gốc.)*
   - *Ví dụ ghép câu cùng người nói (khoảng nghỉ `0.17s`):*
     - Trước: `12 (00:01:02,100 --> 00:01:04,200)` `"Tôi định ký hợp đồng,\nnhưng sếp bảo"` + `13 (00:01:04,370 --> 00:01:05,900)` `"chờ đến thứ Hai."`
     - Sau: `12 (00:01:02,100 --> 00:01:05,900)` `"Tôi định ký hợp đồng, nhưng sếp bảo chờ đến thứ Hai."` (chia 2 dòng cân đối `≤ 42` ký tự/dòng).
   - *Ví dụ tách block đa câu quá dài:*
     - Trước: `80 (00:05:10,000 --> 00:05:14,200)` `"Họ đang truy lùng tôi,\ntôi cần ai đó ngay lúc này. Tôi cần luật sư."`
     - Sau: `80 (00:05:10,000 --> 00:05:12,600)` `"Họ đang truy lùng tôi,\ntôi cần ai đó ngay lúc này."` + `81 (00:05:12,750 --> 00:05:14,200)` `"Tôi cần luật sư."`
   - *Ví dụ dời mảnh câu bị cắt lệch sang đúng block câu:*
     - Trước: `40 (00:02:10,000 --> 00:02:11,500)` `"Có thể lấy giúp tôi cái..."` + `41 (00:02:11,700 --> 00:02:15,500)` `"túi hồ sơ kia không? Trễ họp mất rồi."`
     - Sau: `40 (00:02:10,000 --> 00:02:13,100)` `"Có thể lấy giúp tôi cái\ntúi hồ sơ kia không?"` + `41 (00:02:13,250 --> 00:02:15,500)` `"Trễ họp mất rồi."`
3. **Văn phong phụ đề (ngắn gọn nhưng đủ ý, câu nào ra câu đấy):**
   - Dịch **ngắn gọn, súc tích nhưng vẫn đầy đủ nội dung**, tự nhiên như lời nói thực tế; có thể lược từ đệm thừa không mang sắc thái quan trọng nhưng không làm rơi ý chính.
   - Bám sát sắc thái, cảm xúc và vai vế từ hình ảnh; tránh dịch word-by-word hoặc giữ cấu trúc câu tiếng Anh cứng nhắc.
   - **Tránh ngắt dòng thừa & giới hạn độ dài dòng:** nếu câu vừa trên `1` dòng (**`≤ 42` ký tự**) thì **để gọn trên 1 dòng duy nhất**, không ngắt đôi vô lý (như `Tôi đã bảo anh\nđừng gọi nữa.`). Chỉ xuống dòng khi dài hơn `42` ký tự, tối đa `2` dòng cân đối (`≤ 42` ký tự/dòng) và ngắt đúng ranh giới cụm nghĩa/mệnh đề.
4. **Tên riêng và thuật ngữ:**
   - Giữ nguyên tên riêng, địa danh, mật danh hoặc thuật ngữ đặc thù nếu không có bản dịch tiếng Việt phổ biến.
5. **Chia batch với file dài (`> 100` block):**
   - Chia thành từng batch **100 block/lần** (không dịch quá 100 block trong một lượt/batch), kèm đúng các ảnh lưới `grid_*.jpg` (hoặc `frame_XXXX.jpg`) thuộc phạm vi block của batch đó.
   - Trước mỗi batch mới, luôn mang theo **bảng xưng hô đã khóa** và **tóm tắt ngắn ngữ cảnh batch trước** (ai đang ở đâu, chuyện gì đang diễn ra, trạng thái cảm xúc hiện tại) để đảm bảo mạch thoại liền mạch.

### Bước 7: Lưu file, kiểm tra đối chiếu và dọn dẹp

Dùng script nội bộ [srt_tool.py](./scripts/srt_tool.py) (chỉ nằm trong `.agents\skills\mkv-srt-vi\scripts\`) để tự động hóa các thao tác lọc/định dạng/kiểm tra thay vì viết lệnh tạm:

- Tách track phụ đề tiếng Anh thường từ `.mkv` (tuyệt đối không lấy SDH): `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" extract-srt "<đường_dẫn_mkv>"` (thêm `--list` để chỉ xem danh sách track)
- Quét trước khi ghép/tách/cân dòng: `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" inspect "<đường_dẫn_srt>"`
- Dò khoảng lặng âm thanh thật khi tách/dời ranh giới câu: `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" silences "<đường_dẫn_mkv>" <start_ts> <end_ts>`
- Ghép JSON bản dịch đúng timestamp gốc (kèm lọc nhạc/credit và ngắt dòng): `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" build "<eng_srt>" "<translations.json>" "<out_vi_srt>" --auto-clean --auto-wrap`
- Lọc nhạc/credit + đánh số `1..N` riêng: `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" clean "<srt>" --in-place`
- Gộp câu ngắn `≤ 42` ký tự về 1 dòng và cân lại dòng dài: `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" wrap "<srt>" --in-place`
- Kiểm tra cuối bắt buộc: `python ".agents\skills\mkv-srt-vi\scripts\srt_tool.py" audit "<out_vi_srt>" --orig "<eng_srt>"`

1. Lưu bản dịch ra file `<tên_gốc>.vi.srt` (UTF-8, CRLF) **cùng thư mục với file `.srt` gốc** (ví dụ: `movie.en.srt` → `movie.en.vi.srt` hoặc `movie.srt` → `movie.vi.srt`).
2. Kiểm tra lại bằng `srt_tool.py audit`: số thứ tự chạy liên tục từ `1` đến `N`; mọi timeline hợp lệ (`start < end`), tăng dần và không chồng lấn; timestamp block giữ nguyên khớp file gốc, block đã ghép có `start` = block đầu và `end` = block cuối, block đã tách bám sát khoảng lặng/tỷ lệ câu; không còn sót dòng nhạc/ký hiệu `♪` hay block credit phụ đề (`Captioning sponsored by`, `Captioned by`...); mọi dòng `≤ 42` ký tự và không ngắt dòng thừa với câu ngắn; không còn dòng tiếng Anh bị bỏ sót ngoài tên riêng/mật danh/thuật ngữ đã chủ đích giữ nguyên.
3. Đảm bảo `specs/<tên_phim>.spec.md` đã được lưu/cập nhật đầy đủ nếu tập vừa dịch có nhân vật mới hoặc mốc thay đổi quan hệ.
4. Xóa thư mục tạm `temp_frames/` sau khi đã lưu và xác nhận file `.vi.srt` hoàn chỉnh.
