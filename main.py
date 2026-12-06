#!/usr/bin/env python3
"""auto-documentary: topic -> finished documentary video, free APIs only.

Gemini  -> script, palette, font, scene plan
Edge-TTS-> narration voice (no key)
Pexels  -> stock video clips (Pollinations image fallback)
Pillow  -> motion graphics (title card, lower-thirds, captions)
MoviePy -> editing + render
"""
import os, re, sys, json, random, asyncio, argparse, subprocess, urllib.parse
import numpy as np, requests, edge_tts
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import (VideoFileClip, ImageClip, AudioFileClip, ColorClip,
                            CompositeVideoClip, CompositeAudioClip,
                            concatenate_videoclips, vfx, afx)
from moviepy.audio.AudioClip import AudioArrayClip

W, H, FPS = 1280, 720, 24
GEMINI_KEY = os.getenv("GEMINI_KEY")
PEXELS_KEY = os.getenv("PEXELS_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
FONTS = ["Roboto", "Lato", "Open Sans", "DejaVu Sans", "Liberation Serif", "Noto Serif"]
VOICES = {"en": "en-US-GuyNeural", "hi": "hi-IN-MadhurNeural", "ur": "ur-PK-AsadNeural"}
LANGNAME = {"en": "English", "hi": "Hindi (Devanagari)", "ur": "Urdu"}
WORK, OUT = "work", "out"


# ---------- helpers ----------
def hexrgb(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def ok_hex(h, default):
    return h if isinstance(h, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", h) else default


def font_path(name, bold=True):
    try:
        p = subprocess.check_output(
            ["fc-match", "-f", "%{file}", f"{name}:{'bold' if bold else 'regular'}"]).decode()
        if p:
            return p
    except Exception:
        pass
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def render_text(text, font_file, size, color, max_w, bg=None, pad=24, align="left"):
    f = ImageFont.truetype(font_file, size)
    dm = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines, cur = [], ""
    for w_ in text.split():
        t = (cur + " " + w_).strip()
        if dm.textlength(t, font=f) <= max_w:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w_
    if cur:
        lines.append(cur)
    lh = int(size * 1.25)
    tw = int(max(dm.textlength(l, font=f) for l in lines))
    img = Image.new("RGBA", (tw + 2 * pad, lh * len(lines) + 2 * pad), bg or (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    for k, l in enumerate(lines):
        x = pad if align == "left" else pad + (tw - dr.textlength(l, font=f)) / 2
        dr.text((x, pad + k * lh), l, font=f, fill=color)
    return np.array(img)


def gradient(c1, c2):
    top, bot = np.array(c1[:3], float), np.array(c2[:3], float)
    ramp = np.linspace(0, 1, H)[:, None, None]
    arr = (top * (1 - ramp) + bot * ramp) * np.ones((1, W, 1))
    return arr.astype("uint8")


def cover(clip):
    s = max(W / clip.w, H / clip.h)
    c = clip.resize(s)
    return c.crop(x_center=c.w / 2, y_center=c.h / 2, width=W, height=H)


# ---------- 1. script / plan (Gemini) ----------
def make_plan(topic, lang, n):
    prompt = (
        f'You are a documentary director. Topic: "{topic}".\n'
        "Return ONLY valid JSON in exactly this shape:\n"
        '{"title":"","subtitle":"",'
        '"palette":{"primary":"#hex dark background","accent":"#hex","text":"#hex"},'
        f'"font":"one of {FONTS}",'
        '"scenes":[{"headline":"2-5 words in English",'
        f'"narration":"2-3 factual, engaging sentences in {LANGNAME[lang]}",'
        '"keywords":["3 english stock-footage search terms, specific to this scene"],'
        '"image_prompt":"english photo description"}]}\n'
        f"Exactly {n} scenes. Title and subtitle in English. Pick palette and font to match the topic's mood."
    )
    for attempt in range(3):
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                params={"key": GEMINI_KEY}, timeout=90,
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"responseMimeType": "application/json"}})
            r.raise_for_status()
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            txt = txt.replace("```json", "").replace("```", "").strip()
            plan = json.loads(txt)
            assert plan["scenes"]
            return plan
        except Exception as e:
            print(f"Gemini attempt {attempt + 1} failed: {e}")
    sys.exit("Gemini plan failed. Check GEMINI_KEY / GEMINI_MODEL.")


# ---------- 2. voice (Edge-TTS) ----------
async def tts(text, voice, path):
    await edge_tts.Communicate(text, voice, rate="-5%").save(path)


# ---------- 3. footage (Pexels -> Pollinations -> gradient) ----------
def pexels_video(keywords, path):
    for kw in keywords:
        try:
            r = requests.get("https://api.pexels.com/videos/search",
                             headers={"Authorization": PEXELS_KEY}, timeout=30,
                             params={"query": kw, "per_page": 6, "orientation": "landscape"}).json()
            vids = r.get("videos", [])
            if not vids:
                continue
            v = random.choice(vids[:4])
            files = [f for f in v["video_files"]
                     if f.get("width") and f["width"] <= 1920 and f.get("file_type") == "video/mp4"]
            if not files:
                continue
            url = sorted(files, key=lambda f: f["width"])[-1]["link"]
            open(path, "wb").write(requests.get(url, timeout=120).content)
            return True
        except Exception as e:
            print("pexels error:", e)
    return False


def pollinations_image(prompt, path):
    try:
        url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt) +
               f"?width={W}&height={H}&nologo=true")
        r = requests.get(url, timeout=120)
        if r.ok and r.headers.get("content-type", "").startswith("image"):
            open(path, "wb").write(r.content)
            return True
    except Exception as e:
        print("pollinations error:", e)
    return False


def background(i, sc, d, pal):
    vp, ip = f"{WORK}/v{i}.mp4", f"{WORK}/i{i}.jpg"
    if pexels_video(sc.get("keywords", []), vp):
        v = VideoFileClip(vp).without_audio()
        v = v.fx(vfx.loop, duration=d) if v.duration < d else v.subclip(0, d)
        return cover(v).set_duration(d)
    if pollinations_image(sc.get("image_prompt", sc["headline"]), ip):
        img = cover(ImageClip(ip).set_duration(d))
        img = img.resize(lambda t: 1 + 0.08 * t / d).set_position("center")  # Ken Burns
        return CompositeVideoClip([img], size=(W, H)).set_duration(d)
    return ImageClip(gradient(pal["primary"], pal["accent"])).set_duration(d)


# ---------- 4. motion graphics ----------
def intro_card(plan, pal, fp, d=4):
    bg = ImageClip(gradient(pal["primary"], tuple(int(c * 0.5) for c in pal["accent"][:3]))).set_duration(d)
    t = ImageClip(render_text(plan["title"].upper(), fp, 72, pal["text"], 1000, align="center")) \
        .set_duration(d).set_position("center").crossfadein(1)
    s = ImageClip(render_text(plan.get("subtitle", ""), fp, 32, pal["accent"], 900, align="center")) \
        .set_duration(d - 1).set_start(1).set_position(("center", H * 0.65)).crossfadein(1)
    line = ColorClip((420, 6), color=pal["accent"][:3]).set_duration(d).set_position(("center", H * 0.6))
    return CompositeVideoClip([bg, line, t, s], size=(W, H)).set_duration(d).fadeout(0.6)


def end_card(pal, fp, d=3):
    bg = ImageClip(gradient(pal["primary"], pal["primary"])).set_duration(d)
    t = ImageClip(render_text("Thanks for watching", fp, 56, pal["text"], 1000, align="center")) \
        .set_duration(d).set_position("center").crossfadein(0.8)
    return CompositeVideoClip([bg, t], size=(W, H)).set_duration(d).fadein(0.6)


def lower_third(headline, pal, fp, d):
    arr = render_text(headline.upper(), fp, 38, pal["text"], 700,
                      bg=pal["accent"][:3] + (225,), pad=18)
    dur = min(4.5, d - 0.3)
    return (ImageClip(arr).set_start(0.3).set_duration(dur)
            .set_position(lambda t: (60 - 500 * max(0, 0.6 - t) / 0.6, 60))
            .crossfadeout(0.4))


def captions(narr, d, fp):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", narr) if s.strip()]
    tot, t, out = sum(len(s) for s in sents), 0.0, []
    for s in sents:
        dur = (d - 0.5) * len(s) / tot
        arr = render_text(s, fp, 30, (255, 255, 255, 255), 1000,
                          bg=(0, 0, 0, 150), pad=14, align="center")
        out.append(ImageClip(arr).set_start(t).set_duration(dur)
                   .set_position(("center", H - arr.shape[0] - 40)))
        t += dur
    return out


# ---------- 5. music ----------
def ambient(duration, sr=44100):
    t = np.linspace(0, duration, int(sr * duration), False)
    sig = sum(a * np.sin(2 * np.pi * f * t) for f, a in
              [(110, .5), (164.8, .35), (220, .3), (277.2, .2)])
    sig *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.08 * t)
    sig = sig / np.max(np.abs(sig)) * 0.5
    return AudioArrayClip(np.stack([sig, sig], 1), fps=sr)


def music_track(duration):
    if os.path.exists("assets/music.mp3"):
        m = AudioFileClip("assets/music.mp3")
        m = afx.audio_loop(m, duration=duration) if m.duration < duration else m.subclip(0, duration)
        return m.volumex(0.12).audio_fadeout(2)
    return ambient(duration).volumex(0.18).audio_fadeout(2)


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("topic")
    ap.add_argument("--lang", default="en", choices=VOICES.keys())
    ap.add_argument("--scenes", type=int, default=6)
    ap.add_argument("--voice", default=None)
    a = ap.parse_args()
    if not GEMINI_KEY or not PEXELS_KEY:
        sys.exit("Set GEMINI_KEY and PEXELS_KEY environment variables.")
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    plan = make_plan(a.topic, a.lang, a.scenes)
    json.dump(plan, open(f"{OUT}/plan.json", "w"), ensure_ascii=False, indent=2)
    p = plan.get("palette", {})
    pal = {"primary": hexrgb(ok_hex(p.get("primary"), "#101820")),
           "accent": hexrgb(ok_hex(p.get("accent"), "#f2aa4c")),
           "text": hexrgb(ok_hex(p.get("text"), "#ffffff"))}
    font = plan.get("font") if plan.get("font") in FONTS else FONTS[0]
    fp = font_path(font)
    voice = a.voice or VOICES[a.lang]
    print(f"Title: {plan['title']} | font: {font} | palette: {p}")

    clips = [intro_card(plan, pal, fp)]
    for i, sc in enumerate(plan["scenes"]):
        print(f"Scene {i + 1}/{len(plan['scenes'])}: {sc['headline']}")
        mp3 = f"{WORK}/a{i}.mp3"
        asyncio.run(tts(sc["narration"], voice, mp3))
        audio = AudioFileClip(mp3)
        d = audio.duration + 0.5
        layers = [background(i, sc, d, pal),
                  ColorClip((W, H), color=(0, 0, 0)).set_opacity(0.22).set_duration(d),
                  lower_third(sc["headline"], pal, fp, d)]
        if a.lang == "en":  # PIL cannot shape Hindi/Urdu text, so captions only for English
            layers += captions(sc["narration"], d, font_path(font, False))
        scene = CompositeVideoClip(layers, size=(W, H)).set_duration(d)
        clips.append(scene.set_audio(audio.set_start(0.1)).fadein(0.4).fadeout(0.4))
    clips.append(end_card(pal, fp))

    final = concatenate_videoclips(clips, method="compose")
    final = final.set_audio(CompositeAudioClip([final.audio, music_track(final.duration)]))
    name = re.sub(r"[^a-z0-9]+", "-", a.topic.lower()).strip("-")[:40] or "documentary"
    path = f"{OUT}/{name}.mp4"
    final.write_videofile(path, fps=FPS, codec="libx264", audio_codec="aac",
                          preset="ultrafast", threads=4)
    print("DONE ->", path)


if __name__ == "__main__":
    main()
