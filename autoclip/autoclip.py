#!/usr/bin/env python3
"""AutoClip: video panjang -> klip 9:16 dengan efek ala CapCut.

Alur:
  fetch       unduh link (YouTube/TikTok/dll) atau salin file lokal
  transcribe  transkrip per kata (faster-whisper)
  render      render klip dari plan.json (dibuat Claude)
  qc          cek hasil (ffprobe + contact sheet)

Contoh:
  python3 autoclip/autoclip.py fetch "https://youtu.be/xxx" -w work
  python3 autoclip/autoclip.py transcribe work/source.mp4
  python3 autoclip/autoclip.py render work/plan.json
"""
import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys

W, H, FPS = 1080, 1920, 30
SFX_VOL = {"whoosh": 0.3, "pop": 0.28, "ding": 0.32, "boom": 0.45}
FONT = "Inter Black"
ACCENT = {  # ASS &HBBGGRR
    "kuning": "&H0000E5FF&",
    "hijau": "&H0033FF66&",
    "merah": "&H003030FF&",
    "biru": "&H00FFB000&",
    "pink": "&H00B469FF&",
}


def run(cmd, quiet=True):
    p = subprocess.run(cmd, capture_output=quiet, text=True)
    if p.returncode != 0:
        tail = (p.stderr or "")[-3000:]
        sys.exit(f"ffmpeg/command gagal:\n{' '.join(cmd)[:600]}\n{tail}")
    return p.stdout if quiet else ""


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_streams", "-show_format", path])
    return json.loads(out)


def video_info(path):
    d = probe(path)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    has_a = any(s["codec_type"] == "audio" for s in d["streams"])
    return int(v["width"]), int(v["height"]), float(d["format"]["duration"]), has_a


# ---------------------------------------------------------------- fetch
def cmd_fetch(a):
    os.makedirs(a.work, exist_ok=True)
    dst = os.path.join(a.work, "source.mp4")
    if os.path.exists(a.src):
        shutil.copy(a.src, dst)
    else:
        run(["yt-dlp", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
             "--merge-output-format", "mp4", "-o", dst, "--no-playlist",
             a.src], quiet=False)
    w, h, dur, _ = video_info(dst)
    print(f"OK {dst} {w}x{h} {dur:.1f}s")


# ----------------------------------------------------------- transcribe
def fmt_ts(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def cmd_transcribe(a):
    from faster_whisper import WhisperModel
    work = os.path.dirname(os.path.abspath(a.video))
    wav = os.path.join(work, "audio16k.wav")
    run(["ffmpeg", "-y", "-i", a.video, "-vn", "-ac", "1",
         "-ar", "16000", wav])
    import wave
    import numpy as np
    with wave.open(wav) as wf:   # baca sendiri: hindari bentrok versi PyAV
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), np.int16)
    audio = pcm.astype(np.float32) / 32768.0
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    segs, info = model.transcribe(
        audio, language=a.lang or None, word_timestamps=True,
        vad_filter=True, beam_size=5)
    words, lines = [], []
    for s in segs:
        lines.append({"s": round(s.start, 2), "e": round(s.end, 2),
                      "text": s.text.strip()})
        for w in s.words or []:
            words.append({"w": w.word.strip(), "s": round(w.start, 2),
                          "e": round(w.end, 2)})
        print(f"[{fmt_ts(s.start)}] {s.text.strip()}", flush=True)
    out = os.path.join(work, "transcript.json")
    with open(out, "w") as f:
        json.dump({"lang": info.language, "words": words,
                   "segments": lines}, f, ensure_ascii=False)
    with open(os.path.join(work, "transcript.txt"), "w") as f:
        for l in lines:
            f.write(f"[{fmt_ts(l['s'])}-{fmt_ts(l['e'])}] {l['text']}\n")
    os.remove(wav)
    print(f"OK {out} ({len(words)} kata, bahasa {info.language})")


# ------------------------------------------------------------- planning
def build_pieces(segments, words, cut_gap):
    """Potong jeda > cut_gap detik (jump cut). Waktu = waktu sumber."""
    pieces = []
    for seg in segments:
        S, E = float(seg["start"]), float(seg["end"])
        ws = [w for w in words if w["s"] >= S - 0.05 and w["e"] <= E + 0.05]
        if cut_gap <= 0 or len(ws) < 2:
            pieces.append([S, E])
            continue
        cur = S
        for w0, w1 in zip(ws, ws[1:]):
            if w1["s"] - w0["e"] > cut_gap:
                pieces.append([cur, min(w0["e"] + 0.12, E)])
                cur = max(w1["s"] - 0.12, S)
        pieces.append([cur, E])
    merged = []
    for p in pieces:
        if merged and p[1] - p[0] < 0.35:
            merged[-1][1] = p[1]
        else:
            merged.append(p)
    return [p for p in merged if p[1] - p[0] > 0.1]


def src_to_out(pieces):
    offs, acc = [], 0.0
    for s, e in pieces:
        offs.append(acc)
        acc += e - s

    def f(t):
        for (s, e), o in zip(pieces, offs):
            if s - 0.01 <= t <= e + 0.01:
                return o + min(max(t - s, 0), e - s)
        return None
    return f, acc


# ------------------------------------------------------------ face crop
_CASCADE = None


def face_x(video, s, e, vw, vh):
    """Median posisi-x wajah terbesar dalam rentang [s,e]; None jika tak ada."""
    global _CASCADE
    import cv2
    if _CASCADE is None:
        _CASCADE = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(video)
    xs, n = [], 0
    t = s + 0.2
    step = max(0.5, (e - s) / 10)
    while t < e:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        t += step
        n += 1
        if not ok:
            continue
        sc = 480 / fr.shape[1]
        g = cv2.cvtColor(cv2.resize(fr, None, fx=sc, fy=sc),
                         cv2.COLOR_BGR2GRAY)
        fs = _CASCADE.detectMultiScale(g, 1.1, 6, minSize=(28, 28))
        if len(fs):
            x, y, w, h = max(fs, key=lambda r: r[2] * r[3])
            if w / g.shape[1] >= 0.075:     # abaikan wajah kecil (shot lebar)
                xs.append((x + w / 2) / sc)
    cap.release()
    if n == 0 or len(xs) < max(1, n * 0.3):
        return None
    return statistics.median(xs)


def piece_layout(video, pieces, layout, vw, vh):
    """Kembalikan list (mode, crop_x) per potongan."""
    cw = int(vh * 9 / 16) // 2 * 2
    if vw / vh < 0.7:            # sumber sudah vertikal
        return [("fill", 0)] * len(pieces)
    res = []
    for s, e in pieces:
        if layout == "blur":
            res.append(("blur", 0))
            continue
        if layout == "center":
            res.append(("crop", (vw - cw) // 2))
            continue
        fx = face_x(video, s, e, vw, vh)
        if fx is None:
            res.append(("blur", 0) if layout == "auto" else
                       ("crop", (vw - cw) // 2))
        else:
            x = int(min(max(fx - cw / 2, 0), vw - cw)) // 2 * 2
            res.append(("crop", x))
    # haluskan: potongan berurutan dgn posisi mirip pakai posisi sama
    for i in range(1, len(res)):
        if res[i][0] == res[i - 1][0] == "crop" and \
                abs(res[i][1] - res[i - 1][1]) < vw * 0.06:
            res[i] = res[i - 1]
    return res


# ---------------------------------------------------------------- beats
def detect_beats(video, start, end):
    """Perkiraan detik ketukan (sumber) di rentang [start,end].
    Onset dari energi bass, tempo lewat autokorelasi 70-180 BPM."""
    import numpy as np
    sr, hop = 11025, 110            # ~100 frame/detik
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t",
         f"{end - start:.3f}", "-i", video, "-ac", "1", "-ar", str(sr),
         "-af", "lowpass=f=180", "-f", "s16le", "-"],
        capture_output=True).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32)
    if len(x) < sr * 3:
        return []
    n = len(x) // hop
    env = np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-9)
    on = np.maximum(np.diff(np.log(env), prepend=np.log(env[0])), 0)
    on = np.convolve(on, np.ones(3) / 3, mode="same")
    fps = sr / hop
    ac = np.correlate(on - on.mean(), on - on.mean(), "full")[n - 1:]
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 70)
    lag = lo + int(np.argmax(ac[lo:hi]))
    phase = max(range(lag), key=lambda p: on[p::lag].sum())
    return [start + i / fps for i in range(phase, n, lag)]


# ---------------------------------------------------------- scene cuts
def scene_cuts(video, segments, thr=0.3):
    """Detik sumber tempat adegan berganti (potongan b-roll bawaan)."""
    import re
    cuts = []
    for sg in segments:
        s, e = float(sg["start"]), float(sg["end"])
        p = subprocess.run(
            ["ffmpeg", "-hide_banner", "-ss", f"{s:.3f}", "-t", f"{e - s:.3f}",
             "-i", video, "-vf", f"scale=160:-2,select='gt(scene,{thr})',"
             "showinfo", "-an", "-f", "null", "-"],
            capture_output=True, text=True).stderr
        for m in re.finditer(r"pts_time:([0-9.]+)", p):
            cuts.append(s + float(m.group(1)))
    return cuts


# --------------------------------------------------------------- easing
def ease(x, smooth=True):
    """clip(x,0,1), dihaluskan smoothstep agar gerak tidak patah."""
    c = f"clip({x},0,1)"
    return f"({c}*{c}*(3-2*{c}))" if smooth else c


def emphasis_zooms(words, dur, cuts=()):
    """Zoom di kata yang ditekankan, jarak 4-9 dtk dan tidak seragam.
    Sinyal: awal kalimat (setelah titik/koma atau jeda), kata panjang,
    tanda seru/tanya. Hindari 0,8 dtk sebelum potongan."""
    def near_cut(t):
        return any(0 <= c - t < 0.8 for c in cuts)

    def score(i, w):
        txt = w["w"].strip()
        prev = words[i - 1]["w"].strip() if i else "."
        sc = 0
        sc += 2 if w.get("gap", 0) > 0.3 or prev[-1:] in ".,?!" else 0
        sc += 1 if len(txt.strip(".,?!")) >= 6 else 0
        sc += 2 if txt[-1:] in "!?" else 0
        return sc

    cands = [(score(i, w), w["s"]) for i, w in enumerate(words)
             if 2.0 < w["s"] < dur - 2.5 and not near_cut(w["s"])]
    out, last, k = [], -99.0, 0
    for sc, t in sorted(cands, key=lambda c: c[1]):
        if sc < 2:
            continue
        need = 5.0 + (k % 3) * 1.8          # 5,0 / 6,8 / 8,6 dtk
        if t - last >= need:
            out.append(t)
            last, k = t, k + 1
    # isi rentang sepi > 10 dtk berulang dengan kandidat terbaik
    changed = True
    while changed:
        changed = False
        marks = [0.5] + sorted(out) + [dur - 1.5]
        for a_, b_ in zip(marks, marks[1:]):
            if b_ - a_ > 10:
                pool = [(sc, t) for sc, t in cands if a_ + 4.5 < t < b_ - 4.5]
                if pool:
                    mid = (a_ + b_) / 2
                    sc, t = max(pool, key=lambda c: (c[0], -abs(c[1] - mid)))
                    out.append(t)
                    changed = True
                    break
    res = []
    for n, t in enumerate(sorted(out)):
        res.append({"t": t - 0.1, "dur": (1.6, 2.4, 2.0)[n % 3],
                    "scale": (1.08, 1.12, 1.1)[n % 3]})
    return res


# ------------------------------------------------------------------ ASS
def ass_color_esc(t):
    return t.replace("{", "(").replace("}", ")").replace("\\", "/")


def ass_time(t):
    t = max(t, 0)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_ass(path, clip, words_out, dur, style):
    acc = ACCENT.get(style.get("accent", "kuning"), ACCENT["kuning"])
    # kotak putih: kata kunci butuh warna gelap supaya terbaca
    box_acc = ACCENT.get(style.get("box_accent", "merah"), ACCENT["merah"])
    font = style.get("font", FONT)
    csize = int(style.get("caption_size", 92))
    cy = int(style.get("caption_margin_v", 620))
    hsize = int(style.get("hook_size", 90))
    hy = int(style.get("hook_margin_v", 300))
    ctay = int(style.get("cta_margin_v", 430))
    ctaa = 8 if style.get("cta_pos", "bawah") == "atas" else 2
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{csize},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,7,3,2,90,150,{cy},1
Style: Hook,{font},{hsize},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,90,90,{hy},1
Style: Title,{font},70,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,16,0,8,90,90,230,1
Style: CTA,{font},76,&H00000000,&H00000000,&H0000E5FF,&H0000E5FF,-1,0,0,0,100,100,0,0,3,20,0,{ctaa},90,90,{ctay},1
Style: Big,{font},150,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,10,4,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    pop = r"{\fscx70\fscy70\t(0,140,\fscx104\fscy104)\t(140,220,\fscx100\fscy100)}"

    def hook_text(txt, kw):
        txt = ass_color_esc(txt).upper()
        for k in kw:
            k = k.upper()
            txt = txt.replace(k, r"{\c" + box_acc + "}" + k +
                              r"{\c&H00000000&}")
        return txt.replace("\n", r"\N")

    kws = clip.get("hook_keywords", [])
    if clip.get("title"):     # judul tetap di atas sepanjang video
        ev.append(("0", 0, dur, "Title",
                   pop + hook_text(clip["title"], kws)))
    elif clip.get("hook"):
        hd = float(clip.get("hook_duration", 3.2))
        soft = r"{\fad(90,220)\fscx88\fscy88\t(0,260,0.6,\fscx100\fscy100)}"
        ev.append(("2", 0.0, min(hd, dur), "Hook",
                   soft + hook_text(clip["hook"], kws)))
    cta = clip.get("cta")
    if cta:   # ajakan di akhir klip (mis. keranjang kuning)
        cd = float(cta.get("dur", 4.0))
        bounce = (r"{\fscx60\fscy60\t(0,160,\fscx108\fscy108)"
                  r"\t(160,260,\fscx100\fscy100)}")
        ev.append(("4", max(dur - cd, 0), dur, "CTA",
                   r"{\fad(120,0)}" + bounce + ass_color_esc(cta["text"]).upper()
                   .replace("\n", r"\N")))
    for ln in clip.get("lines", []):     # lirik / teks baris manual
        hl = ln.get("hl")
        txt = ass_color_esc(ln["text"]).upper()
        if hl:
            txt = txt.replace(hl.upper(), r"{\c" + acc + "}" + hl.upper()
                              + r"{\c&H00FFFFFF&}")
        ev.append(("1", ln["t"], ln["t"] + ln.get("dur", 2.0), "Cap",
                   r"{\fad(90,120)\fscx92\fscy92"
                   r"\t(0,200,0.6,\fscx100\fscy100)}" + txt))
    for b in clip.get("big_text", []):   # teks besar tengah (reaksi)
        ev.append(("3", b["t"], b["t"] + b.get("dur", 1.0), "Big",
                   pop + ass_color_esc(b["text"]).upper()))

    # subtitle karaoke per kata
    if clip.get("captions", True) and words_out:
        maxw = int(style.get("words_per_line", 3))
        groups, g = [], []
        for w in words_out:
            brk = g and (len(g) >= maxw or w["s"] - g[-1]["e"] > 0.45 or
                         g[-1]["w"][-1:] in ".,?!")
            if brk:
                groups.append(g)
                g = []
            g.append(w)
        if g:
            groups.append(g)
        for gi, g in enumerate(groups):
            gend = g[-1]["e"] + 0.25
            if gi + 1 < len(groups):
                gend = min(gend, groups[gi + 1][0]["s"])
            for i, w in enumerate(g):
                s = w["s"]
                e = g[i + 1]["s"] if i + 1 < len(g) else gend
                if e - s < 0.04:
                    continue
                parts = []
                for j, x in enumerate(g):
                    t = ass_color_esc(x["w"]).upper()
                    if j == i:
                        t = (r"{\c" + acc +
                             r"\fscx106\fscy106\t(0,120,\fscx100\fscy100)}" +
                             t + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                    parts.append(t)
                fin = 70 if i == 0 else 0
                fout = 70 if i + 1 == len(g) else 0
                fad = r"{\fad(%d,%d)}" % (fin, fout) if fin or fout else ""
                ev.append(("1", s, e, "Cap", fad + " ".join(parts)))
    with open(path, "w") as f:
        f.write(hdr)
        for layer, s, e, st, tx in ev:
            f.write(f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},"
                    f"{st},,0,0,0,,{tx}\n")


# ------------------------------------------------------------------ SFX
def make_sfx(work):
    d = os.path.join(work, "sfx")
    os.makedirs(d, exist_ok=True)
    recipes = {
        "whoosh": "anoisesrc=d=0.45:c=pink:a=0.6,highpass=f=300,"
                  "lowpass=f=6000,afade=t=in:d=0.25,"
                  "afade=t=out:st=0.25:d=0.2,volume=0.9",
        "pop": "sine=f=1100:d=0.09,afade=t=out:st=0.02:d=0.07,volume=0.7",
        "boom": "sine=f=55:d=0.5,afade=t=out:st=0.05:d=0.45,volume=1.6",
        "ding": "sine=f=1760:d=0.35,afade=t=out:st=0.03:d=0.32,volume=0.5",
    }
    for k, r in recipes.items():
        p = os.path.join(d, k + ".wav")
        if not os.path.exists(p):
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", r, "-ac", "2",
                 "-ar", "48000", p])
    return d


# ---------------------------------------------------------------- render
def render_clip(plan, clip, idx, words, out_dir, work):
    src = plan["source"]
    vw, vh, vdur, has_a = video_info(src)
    style = {**plan.get("style", {}), **clip.get("style", {})}
    cut_gap = float(clip.get("cut_silence", style.get("cut_silence", 0.6)))
    segs = clip["segments"]
    pieces = build_pieces(segs, words, cut_gap)
    if style.get("split_scenes"):
        sc_ = scene_cuts(src, segs)
        split = []
        for a_, b_ in pieces:
            pts = [a_] + [c for c in sc_ if a_ + 0.4 < c < b_ - 0.4] + [b_]
            split += [[p, q] for p, q in zip(pts, pts[1:])]
        pieces = split
    pieces = [[max(0, s), min(vdur, e)] for s, e in pieces]
    mapf, dur = src_to_out(pieces)
    lay = piece_layout(src, pieces, clip.get("layout", "auto"), vw, vh)

    # kata pada timeline hasil
    words_out = []
    prev_e = None
    for w in words:
        a, b = mapf(w["s"]), mapf(w["e"])
        if a is not None and b is not None and b > a:
            # jeda diukur di sumber (sebelum jeda dipotong)
            gap = w["s"] - prev_e if prev_e is not None else 0
            words_out.append({"w": w["w"], "s": a, "e": b, "gap": gap})
        prev_e = w["e"]
    for fx in clip.get("fix_words", {}).items():   # koreksi nama/istilah
        for w in words_out:
            if w["w"].strip(".,?!").lower() == fx[0].lower():
                w["w"] = fx[1]

    # ---- efek (waktu = detik di klip jadi; atau "src" = detik sumber)
    for key in ("zooms", "shakes", "big_text", "sfx", "lines"):
        for e in clip.get(key, []):
            if "src" in e:
                e["t"] = mapf(float(e["src"]))
                if e["t"] is None:
                    sys.exit(f"{key} src={e['src']} di luar segmen klip")
    zooms = list(clip.get("zooms", []))
    shakes = clip.get("shakes", [])
    flashes = list(clip.get("flashes", []))
    if clip.get("flash_on_jumps", True) and len(segs) > 1:
        # tandai lompatan waktu antar segmen (Mode K)
        for sg in segs[1:]:
            ot = mapf(float(sg["start"]))
            if ot is not None:
                flashes.append(ot)
    smooth = style.get("smooth", True)
    rin, rout = (0.45, 0.5) if smooth else (0.12, 0.25)
    # semua titik potong di timeline hasil: sambungan potongan + adegan sumber
    cuts, acc = [], 0.0
    for a_, b_ in pieces[:-1]:
        acc += b_ - a_
        cuts.append(acc)
    if smooth:
        for c in scene_cuts(src, segs):
            oc = mapf(c)
            if oc is not None and 0.3 < oc < dur - 0.3:
                cuts.append(oc)
    cuts = sorted(set(round(c, 3) for c in cuts))
    if not zooms and clip.get("auto_zoom", True) and words_out:
        zooms = emphasis_zooms(words_out, dur, cuts if smooth else ())
    zterms = []
    for z in zooms:
        t0, sc = z["t"], z.get("scale", 1.15) - 1
        t1 = t0 + z.get("dur", 1.5)
        nxt = next((c for c in cuts if c > t0), None)
        if smooth and nxt is not None and nxt - t0 < rin + 0.25:
            continue        # terlalu mepet potongan: lewati, tidak dipaksa
        if smooth and nxt is not None and nxt <= t1 + rout + 1.2:
            # tahan zoom lalu kembali normal tepat di potongan (natural)
            zterms.append(f"{sc:.3f}*" + ease(f"(t-{t0:.2f})/{rin}") +
                          f"*between(t,{t0:.2f},{nxt - 0.001:.3f})")
        else:
            zterms.append(f"{sc:.3f}*" + ease(f"(t-{t0:.2f})/{rin}", smooth)
                          + "*" + ease(f"({t1:.2f}-t)/{rout}", smooth))
    zterms += [(f"0.06*" + ease(f"(t-{s['t'] - 0.1:.2f})/0.1", smooth) + "*"
                + ease(f"({s['t'] + s.get('dur', 0.4) + 0.25:.2f}-t)/0.25", smooth))
               if smooth else
               f"0.07*between(t,{s['t'] - 0.05:.2f},{s['t'] + s.get('dur', 0.4) + 0.05:.2f})"
               for s in shakes]
    beat = style.get("beat_pulse")       # mis. 0.04 = denyut 4%
    if beat:
        every = int(style.get("beat_every", 4))
        bts = []
        for sg in segs:
            bb = detect_beats(src, float(sg["start"]), float(sg["end"]))
            bts += [mapf(b) for b in bb[::every]]
        for bt in [b for b in bts if b is not None and b < dur - 0.3]:
            zterms.append(f"{float(beat):.3f}*" + ease(f"(t-{bt - 0.06:.3f})/0.06")
                          + "*" + ease(f"({bt + 0.45:.3f}-t)/0.39"))
    # jump cut di dalam satu segmen: selang-seling framing 100%/106%
    # (cara editor menyamarkan potongan jeda) + dorongan kamera pelan
    if smooth:
        offs, acc = [], 0.0
        for a_, b_ in pieces:
            offs.append((acc, acc + b_ - a_))
            acc += b_ - a_
        seg_of = [next((k for k, sg in enumerate(segs)
                        if sg["start"] - 0.2 <= a_ <= sg["end"]), 0)
                  for a_, _ in pieces]
        alt, prev = 0, None
        for (o0, o1), sg in zip(offs, seg_of):
            alt = alt + 1 if sg == prev else 0
            prev = sg
            if alt % 2 and len(pieces) <= 60:
                zterms.append(f"0.06*between(t,{o0:.3f},{o1 - 0.001:.3f})")
        push = float(style.get("drift", 0.025))
        shots = [0.0] + cuts + [dur]
        if push and len(shots) <= 80:
            for a_, b_ in zip(shots, shots[1:]):
                if b_ - a_ > 0.5:
                    zterms.append(f"between(t,{a_:.3f},{b_ - 0.001:.3f})*"
                                  f"{push}*(t-{a_:.3f})/{b_ - a_:.3f}")
    Z = "(1+" + "+".join(zterms) + ")" if zterms else "1"
    shk = "+".join(f"between(t,{s['t']:.2f},{s['t'] + s.get('dur', 0.4):.2f})"
                   for s in shakes) or "0"

    # ---- filter graph
    fc = []
    cw = int(vh * 9 / 16) // 2 * 2
    for i, ((s, e), (mode, x)) in enumerate(zip(pieces, lay)):
        base = (f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,"
                f"fps={FPS},")
        if mode == "crop":
            fc.append(base + f"crop={cw}:{vh}:{x}:0,scale={W}:{H},"
                      f"setsar=1[v{i}]")
        elif mode == "fill":
            fc.append(base + f"scale={W}:{H}:force_original_aspect_ratio="
                      f"increase,crop={W}:{H},setsar=1[v{i}]")
        else:  # kanvas blur
            fc.append(base + f"split[a{i}][b{i}];"
                      f"[a{i}]scale={W // 4}:{H // 4}:force_original_aspect_"
                      f"ratio=increase,crop={W // 4}:{H // 4},gblur=sigma=8,"
                      f"eq=brightness=-0.12:saturation=1.2,scale={W}:{H}[bg{i}];"
                      f"[b{i}]scale={W}:-2[fg{i}];[bg{i}][fg{i}]overlay="
                      f"(W-w)/2:(H-h)/2,setsar=1[v{i}]")
        if has_a:
            fc.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},"
                      f"asetpts=PTS-STARTPTS,afade=t=in:d=0.012,"
                      f"afade=t=out:st={max(e - s - 0.018, 0):.3f}:d=0.018[a{i}x]")
        else:
            fc.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{e - s:.3f}[a{i}x]")
    n = len(pieces)
    fc.append("".join(f"[v{i}][a{i}x]" for i in range(n)) +
              f"concat=n={n}:v=1:a=1[vc][ac]")

    post = [f"scale=w='trunc({W}*{Z}/2)*2':h='trunc({H}*{Z}/2)*2':eval=frame",
            f"crop={W}:{H}:x='clip((iw-{W})/2+28*sin(t*47)*({shk}),0,iw-{W})'"
            f":y='clip((ih-{H})/2+28*cos(t*53)*({shk}),0,ih-{H})'"]
    if smooth:   # guncang meredam, bukan getar konstan
        damp = "+".join(
            f"between(t,{s['t']:.2f},{s['t'] + s.get('dur', 0.4):.2f})"
            f"*exp(-6*(t-{s['t']:.2f}))" for s in shakes) or "0"
        post[1] = (f"crop={W}:{H}:x='clip((iw-{W})/2+30*sin(t*31)*({damp}),"
                   f"0,iw-{W})':y='clip((ih-{H})/2+22*cos(t*37)*({damp}),"
                   f"0,ih-{H})'")
    grade = style.get("grade", "vivid")
    if grade == "vivid":
        post.append("eq=contrast=1.06:saturation=1.15,unsharp=5:5:0.5")
    elif grade == "dark":
        post.append("eq=contrast=1.1:saturation=0.9:brightness=-0.03,"
                    "vignette=PI/5")
    if flashes:
        if smooth:
            fl = "+".join(f"0.32*max(0,1-abs(t-{t:.2f})/0.13)"
                          for t in flashes)
        else:
            fl = "+".join(f"0.55*between(t,{t - 0.02:.2f},{t + 0.09:.2f})"
                          for t in flashes)
        post.append(f"eq=brightness='{fl}':eval=frame")
    gl = clip.get("glitch")
    if gl is not None:
        post.append(f"rgbashift=rh=14:bh=-14:enable='between(t,{gl:.2f},"
                    f"{gl + 0.18:.2f})'")
    for c in clip.get("cover", []):   # tutup teks bawaan sumber (mis. judul)
        post.append(f"drawbox=x={c['x']}:y={c['y']}:w={c['w']}:h={c['h']}:"
                    f"color={c.get('color', 'white')}:t=fill:"
                    f"enable='between(t,{c.get('from', 0)},{c.get('until', 3.2)})'")
    ass = os.path.join(work, f"clip{idx}.ass")
    write_ass(ass, clip, words_out, dur, style)
    post.append(f"ass='{ass}'")
    fc.append("[vc]" + ",".join(post) + "[vp]")
    if clip.get("progress_bar", style.get("progress_bar", True)):
        fc.append(f"color=c=0xFFE500:s={W}x12:r={FPS}[bar];"
                  f"[vp][bar]overlay=x='-W+W*t/{dur:.3f}':y=0:shortest=1[vo]")
    else:
        fc.append("[vp]null[vo]")

    # ---- audio: SFX, musik, loudnorm
    inputs = ["-i", src]
    sfx_dir = make_sfx(work)
    sfx = list(clip.get("sfx", []))
    if not sfx and clip.get("auto_sfx", True):
        if clip.get("hook") or clip.get("title"):
            sfx.append({"t": 0.0, "type": "pop"})
        for t in flashes[:2]:
            sfx.append({"t": max(t - 0.25, 0), "type": "whoosh"})
        for s in shakes[:1]:
            sfx.append({"t": s["t"], "type": "boom"})
        if clip.get("cta"):
            sfx.append({"t": max(dur - float(clip["cta"].get("dur", 4.0)), 0),
                        "type": "ding"})
    amix = ["[ac]"]
    k = 1
    for s in sfx:
        inputs += ["-i", os.path.join(sfx_dir, s["type"] + ".wav")]
        ms = int(max(s["t"], 0) * 1000)
        fc.append(f"[{k}:a]adelay={ms}|{ms},volume={s.get('vol', SFX_VOL.get(s['type'], 0.4))}[s{k}]")
        amix.append(f"[s{k}]")
        k += 1
    music = clip.get("music", style.get("music"))
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        mv = clip.get("music_vol", style.get("music_vol", 0.08))
        fc.append(f"[ac]asplit[ac1][ac2];[{k}:a]volume={mv},"
                  f"aformat=channel_layouts=stereo[m];[m][ac2]"
                  f"sidechaincompress=threshold=0.02:ratio=6:release=400[md]")
        amix[0] = "[ac1]"
        amix.append("[md]")
    fc.append("".join(amix) + f"amix=inputs={len(amix)}:normalize=0:"
              f"duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,"
              f"aresample=48000[ao]")

    name = clip.get("name", f"Klip {idx}")
    safe = "".join(c for c in name if c not in '/\\:*?"<>|').strip()
    out = os.path.join(out_dir, f"{safe}.mp4")
    gpath = os.path.join(work, f"clip{idx}.filter")
    with open(gpath, "w") as f:
        f.write(";\n".join(fc))
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           *inputs, "-filter_complex_script", gpath,
           "-map", "[vo]", "-map", "[ao]", "-t", f"{dur:.3f}",
           "-c:v", "libx264", "-preset", style.get("preset", "veryfast"),
           "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    run(cmd)
    return out, dur, pieces, lay


def cmd_render(a):
    plan_path = os.path.abspath(a.plan)
    with open(plan_path) as f:
        plan = json.load(f)
    base = os.path.dirname(plan_path)
    for k in ("source", "transcript"):
        if plan.get(k) and not os.path.isabs(plan[k]):
            plan[k] = os.path.join(base, plan[k])
    words = []
    if plan.get("transcript") and os.path.exists(plan["transcript"]):
        with open(plan["transcript"]) as f:
            words = json.load(f)["words"]
    out_dir = os.path.join(base, plan.get("out_dir", "out"))
    work = os.path.join(base, ".render")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    only = set(a.only or [])
    for i, clip in enumerate(plan["clips"], 1):
        if only and i not in only:
            continue
        out, dur, pieces, lay = render_clip(plan, clip, i, words, out_dir, work)
        modes = ",".join(sorted({m for m, _ in lay}))
        print(f"OK {out}  {dur:.1f}s  {len(pieces)} potongan  layout={modes}",
              flush=True)
        if not a.no_qc:
            qc(out)


# -------------------------------------------------------------------- QC
def qc(path):
    w, h, dur, has_a = video_info(path)
    sheet = os.path.splitext(path)[0] + " - QC.jpg"
    run(["ffmpeg", "-y", "-i", path, "-vf",
         f"fps={min(2, 24 / max(dur, 1)):.3f},scale=216:-2,tile=8x3",
         "-frames:v", "1", "-q:v", "4", sheet])
    loud = subprocess.run(
        ["ffmpeg", "-i", path, "-af", "ebur128", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    lufs = [l for l in loud.splitlines() if l.strip().startswith("I:")]
    ok = (w, h) == (W, H) and has_a
    print(f"   QC {'LULUS' if ok else 'CEK'}: {w}x{h}, {dur:.1f}s, "
          f"audio={'ya' if has_a else 'TIDAK'}, "
          f"loudness {lufs[-1].split()[1] if lufs else '?'} LUFS, "
          f"sheet={sheet}")


def cmd_qc(a):
    for p in a.files:
        qc(p)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("fetch")
    p.add_argument("src")
    p.add_argument("-w", "--work", default="work")
    p.set_defaults(fn=cmd_fetch)
    p = sp.add_parser("transcribe")
    p.add_argument("video")
    p.add_argument("--model", default="small")
    p.add_argument("--lang", default="id", help="kosongkan '' untuk auto")
    p.set_defaults(fn=cmd_transcribe)
    p = sp.add_parser("render")
    p.add_argument("plan")
    p.add_argument("--only", type=int, nargs="*")
    p.add_argument("--no-qc", action="store_true")
    p.set_defaults(fn=cmd_render)
    p = sp.add_parser("qc")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_qc)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
