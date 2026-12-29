import os
import asyncio
import edge_tts
from google import genai
from moviepy.editor import VideoFileClip, AudioFileClip
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# 1. Generate a daily script using Gemini
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
prompt = "Write a 30-second fascinating psychology fact for a YouTube Short. Output ONLY the spoken narration text, no hashtags or titles."
script = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt).text.strip()

# 2. Convert script to free AI voiceover
async def make_voice():
    communicate = edge_tts.Communicate(script, "en-US-ChristopherNeural")
    await communicate.save("voice.mp3")

asyncio.run(make_voice())

# 3. Combine voiceover with your background video
audio = AudioFileClip("voice.mp3")
video = VideoFileClip("bg.mp4").subclip(0, audio.duration + 0.5).set_audio(audio)
video.write_videofile("final_short.mp4", fps=24, codec="libx264", audio_codec="aac")

# 4. Upload automatically to YouTube Shorts
creds = Credentials(
    None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"],
    token_uri="https://" + "oauth2." + "googleapis.com" + "/token",
    client_id=os.environ["YT_CLIENT_ID"],
    client_secret=os.environ["YT_CLIENT_SECRET"],
)
youtube = build("youtube", "v3", credentials=creds)

request = youtube.videos().insert(
    part="snippet,status",
    body={
        "snippet": {
            "title": "Did you know this psychology fact? #shorts",
            "description": f"{script}\n\n#shorts #facts #psychology",
            "categoryId": "27"
        },
        "status": {"privacyStatus": "private"}
    },
    media_body=MediaFileUpload("final_short.mp4")
)
request.execute()
print("Video uploaded successfully!")
