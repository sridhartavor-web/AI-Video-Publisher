import os
import time
import PIL.Image
PIL.Image.ANTIALIAS = PIL.Image.LANCZOS
import glob
import json
import random
import numpy as np
import soundfile as sf
import requests
from kokoro import KPipeline
from google import genai
from moviepy.config import change_settings
from moviepy.editor import (
    VideoFileClip, AudioFileClip, TextClip,
    CompositeVideoClip, CompositeAudioClip, concatenate_videoclips
)
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# Auto-detect ImageMagick binary on Ubuntu 24.04
magick_bins = glob.glob("/usr/bin/magick") or glob.glob("/usr/bin/convert")
if magick_bins:
    change_settings({"IMAGEMAGICK_BINARY": magick_bins[0]})

# Initialize local neural TTS voice
tts_pipeline = KPipeline(lang_code="a")
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

# 1. Generate a visual-first 8-scene dramatic story (~20 seconds) with auto-retry
prompt = """Write a thrilling 20-second YouTube Short script about a dramatic real-world phenomenon in nature, space, the deep ocean, extreme weather, or survival science.
Rules:
- Choose a topic with vivid, real-world visuals (e.g., lightning strikes, deep sea predators, volcanoes, black holes, tornadoes, extreme survival).
- Break into exactly 8 ultra-short, punchy scenes (6-8 words per scene, ~55 words total).
- Scene 1: Immediate shocking hook (zero intro).
- Scene 8: Mind-blowing final twist or survival fact.
- For each scene, provide a 2-word search query for dramatic real stock video footage that directly matches the sentence (e.g. "lightning strike", "shark swimming", "volcano lava", "astronaut space", "tornado storm", "ocean waves").
- Return ONLY valid JSON:
{
  "title": "Curiosity title under 45 chars with 1 emoji",
  "scenes": [
    {"narration": "Scene 1 sentence.", "visual": "two words"},
    {"narration": "Scene 2 sentence.", "visual": "two words"},
    {"narration": "Scene 3 sentence.", "visual": "two words"},
    {"narration": "Scene 4 sentence.", "visual": "two words"},
    {"narration": "Scene 5 sentence.", "visual": "two words"},
    {"narration": "Scene 6 sentence.", "visual": "two words"},
    {"narration": "Scene 7 sentence.", "visual": "two words"},
    {"narration": "Scene 8 sentence.", "visual": "two words"}
  ]
}"""

raw = None
for m in ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3-flash-preview"]:
    for attempt in range(3):
        try:
            raw = client.models.generate_content(model=m, contents=prompt).text.strip()
            break
        except Exception as e:
            print(f"{m} busy (attempt {attempt+1}): {e}")
            time.sleep(5)
    if raw:
        break

if not raw:
    raise RuntimeError("All Gemini models temporarily unavailable after retries.")

raw = raw.replace("```json", "").replace("```", "").strip()
story = json.loads(raw)
title = story["title"]
scenes = story["scenes"]

# 2. Synthesize cinematic sound effects (whoosh transition + low tension bed)
def create_sound_effects(total_duration):
    sr = 24000
    w_len = int(0.25 * sr)
    t_w = np.linspace(0, 0.25, w_len)
    noise = np.random.normal(0, 1, w_len)
    env = np.sin(np.pi * (t_w / 0.25)) ** 2
    whoosh = np.convolve(noise * env, np.ones(15)/15, mode="same") * 0.22
    sf.write("whoosh.wav", whoosh, sr)

    n_samples = int(total_duration * sr)
    t = np.linspace(0, total_duration, n_samples)
    bass = np.sin(2 * np.pi * 55 * t) * 0.045
    pulse = 0.6 + 0.4 * np.sin(2 * np.pi * 1.5 * t)
    sf.write("tension.wav", bass * pulse, sr)

# 3. Download matching dramatic stock video clip from Pixabay
used_ids = set()
def fetch_pixabay_clip(query, filename):
    api_key = os.environ["PIXABAY_API_KEY"]
    base = "https://" + "pixabay.com" + "/api/videos/"
    url = f"{base}?key={api_key}&q={requests.utils.quote(query)}&per_page=8"
    res = requests.get(url).json()
    hits = [h for h in res.get("hits", []) if h["id"] not in used_ids]
    if not hits:
        first_word = query.split()[0]
        res = requests.get(f"{base}?key={api_key}&q={requests.utils.quote(first_word)}&per_page=8").json()
        hits = [h for h in res.get("hits", []) if h["id"] not in used_ids] or res.get("hits", [])
    if not hits:
        res = requests.get(f"{base}?key={api_key}&q=nature+storm&per_page=10").json()
        hits = res.get("hits", [])
    chosen = random.choice(hits)
    used_ids.add(chosen["id"])
    videos = chosen["videos"]
    video_url = videos.get("medium", {}).get("url") or videos.get("small", {}).get("url")
    with open(filename, "wb") as f:
        f.write(requests.get(video_url).content)

# 4. Generate rich blended voiceover + rapid moving clips + captions + SFX
def make_voice(text, filename):
    generator = tts_pipeline(text, voice="am_adam,am_michael", speed=1.18)
    audio_chunks = [audio for _, _, audio in generator]
    sf.write(filename, np.concatenate(audio_chunks), 24000)

def build_scenes():
    final_clips = []
    cut_times = []
    current_t = 0.0

    for idx, scene in enumerate(scenes):
        voice_file = f"voice_{idx}.wav"
        clip_file = f"clip_{idx}.mp4"

        make_voice(scene["narration"], voice_file)
        audio = AudioFileClip(voice_file)
        dur = audio.duration + 0.06

        if idx > 0:
            cut_times.append(current_t)
        current_t += dur

        fetch_pixabay_clip(scene["visual"], clip_file)
        vid = VideoFileClip(clip_file).without_audio()
        if vid.duration < dur:
            vid = vid.loop(duration=dur)
        else:
            vid = vid.subclip(0, dur)
        vid = vid.resize(height=1920)
        vid = vid.crop(x_center=vid.w / 2, width=1080)
        vid = vid.resize(lambda t: 1.0 + 0.06 * (t / dur))

        words = scene["narration"].split()
        word_dur = audio.duration / max(len(words), 1)
        overlays = [vid]
        for w_i in range(0, len(words), 2):
            chunk = " ".join(words[w_i:w_i+2]).upper()
            st = w_i * word_dur
            et = min((w_i + 2) * word_dur, dur)
            txt = (
                TextClip(
                    chunk,
                    fontsize=90,
                    color="yellow",
                    font="DejaVu-Sans-Bold",
                    stroke_color="black",
                    stroke_width=5,
                    method="caption",
                    size=(940, None)
                )
                .set_position(("center", "center"))
                .set_start(st)
                .set_duration(et - st)
            )
            overlays.append(txt)

        scene_comp = CompositeVideoClip(overlays, size=(1080, 1920)).set_audio(audio)
        final_clips.append(scene_comp)

    video_concat = concatenate_videoclips(final_clips, method="compose")

    create_sound_effects(video_concat.duration)
    audio_layers = [video_concat.audio, AudioFileClip("tension.wav").set_duration(video_concat.duration)]
    whoosh_base = AudioFileClip("whoosh.wav")
    for ct in cut_times:
        audio_layers.append(whoosh_base.set_start(max(0, ct - 0.1)))

    master_audio = CompositeAudioClip(audio_layers)
    return video_concat.set_audio(master_audio)

final_video = build_scenes()
final_video.write_videofile("final_short.mp4", fps=30, codec="libx264", audio_codec="aac")

# 5. Upload to YouTube Shorts
creds = Credentials(
    None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"],
    token_uri="https://" + "oauth2." + "googleapis.com" + "/token",
    client_id=os.environ["YT_CLIENT_ID"],
    client_secret=os.environ["YT_CLIENT_SECRET"],
)
youtube = build("youtube", "v3", credentials=creds)

full_script = " ".join([s["narration"] for s in scenes])
youtube.videos().insert(
    part="snippet,status",
    body={
        "snippet": {
            "title": f"{title} #shorts",
            "description": f"{full_script}\n\n#shorts #facts #nature #science #space",
            "categoryId": "28"
        },
        "status": {"privacyStatus": "private"}
    },
    media_body=MediaFileUpload("final_short.mp4")
).execute()
print("Uploaded alive multi-scene Short:", title)
