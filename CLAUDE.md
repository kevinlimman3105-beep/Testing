# AutoClip: instruksi untuk Claude

Repo ini adalah sistem clipping otomatis. User mengirim video dari HP
(lewat aplikasi Claude), lalu **Claude yang memilih momen, menulis rencana
edit, merender, dan mengirim MP4 jadi**. Balas dalam Bahasa Indonesia.

## Alur kerja (jalankan tanpa banyak tanya)

1. **Siapkan alat** (sekali per container, lewati jika sudah ada):
   `pip install --break-system-packages -q -r requirements.txt`
2. **Ambil video** ke `work/<nama>/source.mp4`:
   - File dari Google Drive: pakai connector Google Drive
     (`search_files` lalu `download_file_content`), simpan sebagai source.mp4.
   - File di repo/upload: `python3 autoclip/autoclip.py fetch <path> -w work/<nama>`.
   - Link (YouTube/TikTok): `fetch <url>` hanya jalan jika host-nya
     diizinkan jaringan. Kalau diblokir, minta user upload ke Google Drive.
3. **Transkrip**: `python3 autoclip/autoclip.py transcribe work/<nama>/source.mp4`
   (default bahasa `id`; `--lang en` untuk Inggris). Hasil:
   `transcript.txt` (dibaca Claude) dan `transcript.json` (per kata).
4. **Pilih momen**: baca `transcript.txt` dan cari state change
   (aha, gangguan, ekspektasi vs realita, bukti). Pakai skill
   `clipper-pro` (Mode A + Z) bila tersedia. Klip 15–60 detik,
   pemicu kuat di 0–3 detik, berhenti tepat setelah payoff.
5. **Tulis `work/<nama>/plan.json`** (format di bawah), lalu render:
   `python3 autoclip/autoclip.py render work/<nama>/plan.json`
6. **QC**: lihat file `* - QC.jpg` dengan Read. Cek subjek tidak terpotong,
   teks terbaca, nama/istilah benar (perbaiki lewat `fix_words`).
7. **Kirim** setiap MP4 dengan SendUserFile + paket posting
   (hook, 3 caption, hashtag, komentar pertama).

Video sumber dan hasil render **jangan di-commit** (`work/` ada di .gitignore).

## Format plan.json

```json
{
  "source": "source.mp4",
  "transcript": "transcript.json",
  "style": {"accent": "kuning", "words_per_line": 3, "grade": "vivid"},
  "clips": [{
    "name": "Klip 1 - judul pendek",
    "segments": [{"start": 120.4, "end": 151.0}],
    "layout": "auto",
    "hook": "DIA KIRA AMAN\nTERNYATA...",
    "hook_keywords": ["TERNYATA"],
    "zooms": [{"t": 6.2, "dur": 1.5, "scale": 1.18}],
    "shakes": [{"t": 14.0, "dur": 0.4}],
    "flashes": [9.8],
    "big_text": [{"t": 20.0, "text": "30 HARI", "dur": 1.0}],
    "fix_words": {"gpt": "GPT"}
  }]
}
```

Waktu `segments` = detik di video sumber. Waktu efek (`zooms`, `shakes`,
`flashes`, `big_text`, `sfx`, `glitch`) = detik di **klip jadi**
(setelah jeda dipotong). Hitung dari `transcript.json` bila perlu.

| Kunci | Isi | Default |
|---|---|---|
| `segments` | 1+ rentang sumber; >1 = klip gabungan (flash + whoosh otomatis di sambungan) | wajib |
| `layout` | `auto` (wajah→crop, tanpa wajah→kanvas blur), `face`, `blur`, `center` | `auto` |
| `hook` / `title` | teks kotak putih di atas; `hook` 0–3 dtk, `title` sepanjang klip | – |
| `cut_silence` | potong jeda lebih dari N detik (jump cut); 0 = mati | 0.6 |
| `zooms` | zoom; kosong + `auto_zoom` = zoom di kata yang ditekankan | auto |
| `shakes` | guncang ≤0,5 dtk (teriakan, benturan) | – |
| `flashes` | flash putih (lompatan waktu) | – |
| `glitch` | 1 detik RGB split | – |
| `big_text` | teks besar di tengah | – |
| `sfx` | `[{"t":0,"type":"pop|whoosh|boom|ding"}]`; kosong = otomatis | auto |
| `music`, `music_vol` | path musik, otomatis ducking saat ada suara | – |
| `grade` | `vivid`, `dark`, `none` | `vivid` |
| `captions` | subtitle karaoke per kata | true |
| `progress_bar` | bar kuning di atas | true |
| `style.accent` | warna kata aktif: kuning, hijau, merah, biru, pink | kuning |
| `cta` | `{"text":"CEK KERANJANG KUNING ↓","dur":4.5}` kotak kuning di akhir + ding | – |
| `style.cta_pos` | `atas` / `bawah` | bawah |
| `style.hook_size`, `hook_margin_v` | ukuran & jarak atas kotak hook | 90, 300 |
| `cover` | `[{"x","y","w","h","until"}]` kotak putih menutup teks bawaan sumber | – |
| `lines` | `[{"src":39,"text":"BELI DI SHOPEE","hl":"SHOPEE","dur":1.9}]` lirik/teks tengah | – |
| `style.split_scenes` | layout dipilih per shot (crop/blur), cocok untuk MV | false |
| `style.beat_pulse`, `beat_every` | zoom kecil di ketukan (deteksi BPM otomatis), mis. 0.035 tiap 4 ketukan | 0 |
| efek `{"src": detik}` | posisi efek pakai detik **sumber**, otomatis dipetakan | – |

## Pelajaran campaign

- Sumber dari brand sering sudah bersubtitle + label produk: pakai
  `captions: false`, `cut_silence: 0`, `grade: none`; tambahkan hook,
  zoom di kalimat kunci, dan CTA saja.
- Hook menimpa judul bawaan: lihat frame detik 1, lalu tutup sisanya
  dengan `cover` supaya hook jadi satu kartu.
- Cek rules: larangan angka (hindari segmen harga / "N varian"),
  larangan AI editing (tanyakan ke user dulu), CTA keranjang kuning.
- File Drive > 10 MB: unduh langsung lewat
  `https://drive.usercontent.google.com/download?id=ID&export=download&confirm=t`.

### Mode halus (default `style.smooth: true`)

- Zoom memakai kurva smoothstep (`0,45 dtk` masuk, `0,5 dtk` keluar)
- Pergantian adegan di sumber dideteksi otomatis (b-roll bawaan).
  Zoom yang dekat potongan **ditahan lalu reset tepat di potongan**;
  zoom yang terlalu mepet potongan dilewati
- Zoom otomatis jatuh di kata yang ditekankan (awal kalimat, kata
  panjang, `?`/`!`), jarak 5–9 dtk tidak seragam, rentang sepi >10 dtk diisi
- Jump cut di dalam satu segmen: framing selang-seling 100%/106%
- Dorongan kamera pelan `style.drift` (default 0.025) per **shot**
- Flash = dip putih lembut, guncang meredam, hook masuk/keluar memudar
- Subtitle: grup kata fade 70 ms; fade audio sambungan 12–18 ms
- SFX tipis (pop 0.28, whoosh 0.3, ding 0.32, boom 0.45)
- `style.smooth: false` mengembalikan gaya "punchy" lama

Aturan rasa: setiap efek harus punya alasan; per 30 dtk maksimal 2–4 zoom,
1 shake, 1 flash, 3 SFX. Hard cut adalah default.
