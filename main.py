draw.rounded_rectangle((55, 55, 455, 135), radius=22, fill=(255, 205, 0))
    draw.text((78, 77), f"ULKAZHCHA  {number + 1}/14", font=font(28), fill="black")

    # Dedicated caption area below the image.
    draw.rounded_rectangle((45, 1510, W - 45, 1855), radius=30, fill=(8, 10, 14))
    lines = textwrap.wrap(caption.upper(), 24)[:3]
    line_height = 78
    total_height = len(lines) * line_height
    y_text = 1680 - total_height // 2
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font(58), stroke_width=1)
        text_width = bbox[2] - bbox[0]
        draw.text(
            ((W - text_width) // 2, y_text),
            line,
            font=font(58),
            fill="white",
            stroke_width=1,
            stroke_fill=(0, 0, 0)
        )
        y_text += line_height

    out = OUT / f"card_{number}.jpg"
    im.save(out, quality=94)
    return out

async def make_voice(text):
    voice = os.getenv("TTS_VOICE", "en-US-ChristopherNeural")
    await edge_tts.Communicate(text, voice, rate="+3%").save(str(OUT / "voice.mp3"))


def render(cards):
    clips = []

    for i, card in enumerate(cards):
        clip = OUT / f"clip_{i}.mp4"

        # Static frame: no zoom, no pan, and no cropping.
        vf = "scale=1080:1920:flags=lanczos,setsar=1,format=yuv420p"

        run([
            "ffmpeg", "-y",
            "-loop", "1",
            "-framerate", "30",
            "-i", str(card),
            "-t", "3",
            "-vf", vf,
            "-r", "30",
            "-an",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "19",
            str(clip)
        ])
        clips.append(clip)

    concat = OUT / "clips.txt"
    concat.write_text(
        "".join("file '" + str(p.resolve()) + "'\\n" for p in clips)
    )

    silent = OUT / "silent.mp4"
    run([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat),
        "-c", "copy",
        str(silent)
    ])

    final = OUT / "short.mp4"
    run([
        "ffmpeg", "-y",
        "-i", str(silent),
        "-i", str(OUT / "voice.mp3"),
        "-map", "0:v",
        "-map", "1:a",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        "-movflags", "+faststart",
        str(final)
    ])
    return final


def upload(video, story):
    data = json.loads(base64.b64decode(os.environ["YOUTUBE_TOKEN_B64"]).decode())
    creds = Credentials.from_authorized_user_info(data, scopes=["https://www.googleapis.com/auth/youtube.upload"])
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": story["title"][:100],
            "description": story["description"] + "\n\nImage credits are provided in the production artifact.",
            "tags": ["human body facts", "science facts", "ULKAZHCHA", "shorts"],
            "categoryId": "27"
        },
        "status": {
            "privacyStatus": os.getenv("UPLOAD_PRIVACY", "private"),
            "selfDeclaredMadeForKids": False
        }
    }
    result = youtube.videos().insert(part="snippet,status", body=body,
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True)).execute()
    (OUT / "upload.txt").write_text("video_id=" + result.get("id", "") + "\n")

def main():
    topic = get_topic()
    story = make_story(topic)
    (OUT / "story.json").write_text(json.dumps(story, indent=2, ensure_ascii=False))
    (OUT / "fact_check_notes.txt").write_text("\n".join(story.get("fact_check_notes", [])))
    cards, credits = [], []
    for i, scene in enumerate(story["scenes"][:14]):
        image, credit = commons_image(scene["search"], i)
        credits.append(credit)
        cards.append(make_card(image, scene["caption"], i))
    (OUT / "credits.txt").write_text("\n".join(credits))
    asyncio.run(make_voice(story["narration"]))
    video = render(cards)
    upload(video, story)

if __name__ == "__main__":
    main()
