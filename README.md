# AutoClip

Video panjang (podcast, stream, vlog) jadi klip vertikal 9:16 siap upload
dengan efek ala CapCut. Claude yang memilih momen dan mengedit; kamu cukup
kirim video dari HP.

## Cara pakai dari HP

1. Upload video ke **Google Drive** (folder bebas, misal `Clip`).
2. Buka aplikasi **Claude** → **Code** → pilih repo `Testing`
   dan environment `Testing`.
3. Ketik misalnya:
   > Clip video "podcast ep 12" di Drive, 3 klip 30–45 detik,
   > hook bahasa Indonesia.
4. Claude mentranskrip, memilih momen, merender, lalu mengirim MP4
   yang bisa langsung disimpan dan diupload ke TikTok/Reels/Shorts.

Minta revisi dengan bahasa biasa: "subtitle lebih besar",
"hook ganti", "klip 2 mulai 3 detik lebih awal".

## Efek yang tersedia

- Reframe 9:16 otomatis: crop ikut wajah, atau kanvas blur
- Subtitle karaoke per kata (kata aktif menyala + pop)
- Teks hook/judul kotak putih, kata kunci berwarna
- Jump cut otomatis (jeda dibuang)
- Zoom hentak, guncang, flash putih, glitch RGB
- Teks besar di tengah, progress bar
- SFX pop/whoosh/boom/ding, musik dengan ducking
- Color grade (vivid/dark), loudness `-14 LUFS`

## Catatan

- Bukan aplikasi CapCut, tapi efek yang tampilannya mirip.
- Link YouTube/TikTok diblokir jaringan cloud; pakai Google Drive.
- Detail teknis untuk Claude ada di `CLAUDE.md`.

## Bot uji coba forex EURUSD (`forex/`)

Terpisah dari AutoClip. GitHub Actions `forex-uji-coba` scan EURUSD tiap jam
dan mengirim sinyal mean reversion + London breakout ke Telegram (risiko 0,25%,
akun Exness Cent). Sinyal baru hanya dikirim mulai `jam_mulai_wib` (17.00 WIB) sampai 24.00. Hasil tiap trade dicatat di `forex/hasil.csv`.
Butuh Secrets `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_CHAT_ID`.
**Status: DIMATIKAN 14 Des 2026** (`"enabled": false`), diganti XAUUSDT Binance di repo sinyal-bot.
