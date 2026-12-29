import os
import PIL.Image
PIL.Image.ANTIALIAS = PIL.Image.LANCZOS
import glob
import json
import random
import asyncio
import requests
import edge_tts
from gtts import gTTS
from google import genai
from moviepy.config import change_settings
from moviepy.editor import (
    VideoFileClip, AudioFileClip, TextClip,
    CompositeVideoClip, concatenate_videoclips
)
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# Auto-detect ImageMagick binary on Ubuntu 24.04
magick_bins = glob.glob("/usr/bin/magick") or glob.glob("/usr/bin/convert")
if magick_bins:
    change_settings({"IMAGEMAGICK_BINARY": magick_bins[0]})

# 1. Generate a 5-scene fast-paced visual story + curiosity title
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
prompt = """Write a viral 30-second YouTube Short script about a bizarre real-world invention, crazy engineering feat, or surprising science/history fact (like Zack D. Films).
Rules:
- Break the story into exactly 5 short, punchy scenes.
- Scene 1 must be an immediate, shocking 1-sentence hook.
- Scene 5 must be a surprising payoff or twist.
- Keep sentences short, active, and conversational (~12-15 words per scene).
- For each scene, provide a 1 or 2-word visual search query for stock video footage (e.g. "welding", "electric car", "rocket").
- Return ONLY valid JSON with this exact structure:
{
  "title": "Catchy curiosity title under 50 chars with 1 emoji",
  "scenes": [
    {"narration": "First sentence here.", "visual": "two words"},
    {"narration": "Second sentence here.", "visual": "two words"},
    {"narration": "Third sentence here.", "visual": "two words"},
    {"narration": "Fourth sentence here.", "visual": "two words"},
    {"narration": "Fifth sentence here.", "visual": "two words"}
  ]
}"""

raw = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt).text.strip()
raw = raw.replace("```json", "").replace("```", "").strip()
story = json.loads(raw)
title = story["title"]
scenes = story["scenes"]

# 2. Download a stock clip from Pixabay for each scene
def fetch_pixabay_clip(query, filename):
    api_key = os.environ["PIXABAY_API_KEY"]
    base = "https://" + "pixabay.com" + "/api/videos/"
    url = f"{base}?key={api_key}&q={requests.utils.quote(query)}&per_page=5"
    res = requests.get(url).json()
    hits = res.get("hits", [])
    if not hits:
        res = requests.get(f"{base}?key={api_key}&q=technology&per_page=5").json()
        hits = res.get("hits", [])
    chosen = random.choice(hits)
    videos = chosen["videos"]
    video_url = videos.get("medium", {}).get("url") or videos.get("small", {}).get("url")
    with open(filename, "wb") as f:
        f.write(requests.get(video_url).content)

# 3. Generate voiceover (tries edge-tts, auto-falls back to Google TTS if IP blocked)
async def make_voice(text, filename):
    try:
        communicate = edge_tts.Communicate(text, "en-US-AndrewMultilingualNeural", rate="+14%")
        await communicate.save(filename)
    except Exception as e:
        print(f"edge-tts blocked ({e}), switching to gTTS fallback...")
        tts = gTTS(text=text, lang="en", slow=False)
        tts.save(filename)

async def build_scenes():
    final_clips = []
    for idx, scene in enumerate(scenes):
        voice_file = f"voice_{idx}.mp3"
        clip_file = f"clip_{idx}.mp4"

        await make_voice(scene["narration"], voice_file)
        audio = AudioFileClip(voice_file)
        dur = audio.duration + 0.15

        fetch_pixabay_clip(scene["visual"], clip_file)
        vid = VideoFileClip(clip_file).without_audio()
        if vid.duration < dur:
            vid = vid.loop(duration=dur)
        else:
            vid = vid.subclip(0, dur)
        vid = vid.resize(height=1920)
        vid = vid.crop(x_center=vid.w / 2, width=1080)
        vid = vid.resize(lambda t: 1 + 0.04 * (t / dur))

        words = scene["narration"].split()
        word_dur = audio.duration / max(len(words), 1)
        overlays = [vid]
        for w_i in range(0, len(words), 3):
            chunk = " ".join(words[w_i:w_i+3]).upper()
            st = w_i * word_dur
            et = min((w_i + 3) * word_dur, dur)
            txt = (
                TextClip(
                    chunk,
                    fontsize=82,
                    color="white",
                    font="DejaVu-Sans-Bold",
                    stroke_color="black",
                    stroke_width=4,
                    method="caption",
                    size=(920, None)
                )
                .set_position(("center", "center"))
                .set_start(st)
                .set_duration(et - st)
            )
            overlays.append(txt)

        scene_comp = CompositeVideoClip(overlays).set_audio(audio)
        final_clips.append(scene_comp)

    return concatenate_videoclips(final_clips, method="compose")

final_video = asyncio.run(build_scenes())
final_video.write_videofile("final_short.mp4", fps=30, codec="libx264", audio_codec="aac")

# 4. Upload to YouTube Shorts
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
            "description": f"{full_script}\n\n#shorts #facts #science #engineering",
            "categoryId": "28"
        },
        "status": {"privacyStatus": "private"}
    },
    media_body=MediaFileUpload("final_short.mp4")
).execute()
print("Uploaded multi-scene Short:", title)
