import os, csv, json, re, base64, subprocess, textwrap, asyncio
from pathlib import Path
import requests, edge_tts, google.generativeai as genai
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

OUT = Path("output")
OUT.mkdir(exist_ok=True)
W, H = 1080, 1920

def run(args):
    subprocess.run(args, check=True)

def get_topic():
    rows = list(csv.DictReader(open("topics.csv", encoding="utf-8")))
    index_file = Path("topic_index.txt")
    index = int(index_file.read_text()) if index_file.exists() else 0
    if index >= len(rows):
        raise RuntimeError("Topic queue exhausted. Add more rows to topics.csv.")
    index_file.write_text(str(index + 1))
    return rows[index]["topic"]


def make_story(topic):
    genai.configure(api_key=os.environ["GEMINI_API_KEY"])

    model = genai.GenerativeModel(
        os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    )

    prompt = (
        "Create an original, scientifically accurate English YouTube Short "
        "for a global audience about: " + topic + ". "

        "Return ONLY valid JSON with these keys: "
        "title (under 65 characters), "
        "description (2 sentences and relevant hashtags), "
        "narration (90-100 spoken words), "
        "scenes (exactly 14 objects), "
        "fact_check_notes (array). "

        "Each of the 14 scene objects must contain: "
        "search and caption. "

        "VISUAL STORYTELLING RULES: "
        "Divide the narration into 14 chronological visual moments. "
        "Every scene must illustrate a different specific moment "
        "or idea from the narration. "

        "Each search must be a detailed, concrete Wikimedia Commons "
        "image search phrase. Describe the actual subject, action, "
        "environment or scientific concept to find. "

        "Avoid generic searches such as human science, medical image "
        "or anatomy. Use specific searches instead. "

        "Do not repeat the same subject, image concept, camera view "
        "or visual idea in different scenes. "

        "Use a mixture of relevant historical photographs, "
        "scientific illustrations, medical diagrams, microscopic "
        "visuals and real-world photographs when appropriate "
        "to the topic. "

        "Every caption must be short, engaging and readable, "
        "preferably 2-6 words. "

        "The first scene must create curiosity immediately. "
        "The middle scenes must progressively reveal the story. "
        "The final scene must deliver the main discovery or "
        "a memorable conclusion. "

        "Keep the narration natural, engaging and easy to understand. "
        "Make it a mini-documentary story, not a generic list. "

        "Avoid invented statistics, fake quotations, medical advice "
        "and unsupported claims. "
        "Do not invent historical photographs or scientific evidence."
    )

    raw = model.generate_content(prompt).text.strip()

    raw = re.sub(
        r"^```(?:json)?|```$",
        "",
        raw,
        flags=re.M
    ).strip()

    story = json.loads(raw)

    if len(story.get("scenes", [])) != 14:
        raise ValueError(
            "Gemini must generate exactly 14 visual scenes."
        )

    return story




# Track images already selected during this video.
USED_COMMONS_IMAGES = set()


def commons_image(query, number):
    headers = {
        "User-Agent": "ULKAZHCHA educational video project/1.0"
    }

    
    search_terms = [
        query,
        query + " photograph",
        query + " scientific illustration",
        query + " medical diagram",
        "human fingerprint",
        "fingerprint pattern",
        "fingerprint close up",
        "fingerprint ridges",
        "human skin fingerprint macro",
        "scientific fingerprint illustration",
        "human anatomy scientific illustration"
    ]

    ]

    for search_term in search_terms:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": search_term,
            "gsrnamespace": 6,
            "gsrlimit": 30,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiurlwidth": 1200
        }

        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params=params,
                headers=headers,
                timeout=30
            )
            response.raise_for_status()

            pages = response.json().get(
                "query", {}
            ).get("pages", {}).values()

            for page in pages:
                title = page.get("title", "")
                info = (page.get("imageinfo") or [{}])[0]

                url = info.get("thumburl") or info.get("url")
                meta = info.get("extmetadata", {})
                license_name = meta.get(
                    "LicenseShortName", {}
                ).get("value")

                artist = meta.get(
                    "Artist", {}
                ).get("value", "Artist not listed")

                # Reject images already used in this video.
                image_id = (
                    page.get("pageid"),
                    url
                )

                if image_id in USED_COMMONS_IMAGES:
                    continue

                # Keep license verification.
                if not url or not license_name:
                    continue

                try:
                    img = requests.get(
                        url,
                        headers=headers,
                        timeout=40
                    )
                    img.raise_for_status()

                    if not img.headers.get(
                        "content-type", ""
                    ).startswith("image/"):
                        continue

                    path = OUT / f"source_{number}.jpg"
                    path.write_bytes(img.content)

                    USED_COMMONS_IMAGES.add(image_id)

                    artist = re.sub(
                        "<[^>]+>", "", artist
                    )

                    credit = (
                        f"{title} | {license_name} | {artist}"
                    )

                    print(
                        f"Scene {number + 1}: "
                        f"{search_term} -> {title}"
                    )

                    return path, credit

                except requests.RequestException:
                    continue

        except requests.RequestException:
            continue

    raise RuntimeError(
        "No unique licensed image found for scene: " + query
    )


def font(size):
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size)

def make_card(source, caption, number):
    im = Image.open(source).convert("RGB")
    ratio = W / H
    if im.width / im.height > ratio:
        new_w = int(im.height * ratio)
        left = (im.width - new_w) // 2
        im = im.crop((left, 0, left + new_w, im.height))
    else:
        new_h = int(im.width / ratio)
        top = max(0, (im.height - new_h) // 2)
        im = im.crop((0, top, im.width, top + new_h))
    im = im.resize((W, H), Image.Resampling.LANCZOS).convert("RGBA")
    shade = Image.new("RGBA", (W, H))
    draw = ImageDraw.Draw(shade)
    for y in range(1120, H):
        draw.line((0, y, W, y), fill=(0, 0, 0, int(220 * (y - 1120) / (H - 1120))))
    im = Image.alpha_composite(im, shade)
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((55, 65, 440, 145), radius=24, fill=(255, 205, 0, 240))
    draw.text((78, 85), f"ULKAZHCHA  {number + 1}/5", font=font(28), fill="black")
    y = H - 430
    for line in textwrap.wrap(caption.upper(), 25)[:3]:
        draw.text((65, y), line, font=font(62), fill="white", stroke_width=3, stroke_fill="black")
        y += 78
    out = OUT / f"card_{number}.jpg"
    im.convert("RGB").save(out, quality=92)
    return out

async def make_voice(text):
    voice = os.getenv("TTS_VOICE", "en-US-ChristopherNeural")
    await edge_tts.Communicate(text, voice, rate="+3%").save(str(OUT / "voice.mp3"))


def render(cards):
    clips = []

    for i, card in enumerate(cards):
        clip = OUT / f"clip_{i}.mp4"

        # Alternate subtle camera movement between scenes.
        if i % 2 == 0:
            zoom = "min(zoom+0.00022,1.075)"
            x_pos = "iw/2-(iw/zoom/2)"
        else:
            zoom = "min(zoom+0.00022,1.075)"
            x_pos = "iw/2-(iw/zoom/2)+((iw-iw/zoom)*0.12)"

        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,"
            f"zoompan=z='{zoom}':"
            f"x='{x_pos}':"
            "y='ih/2-(ih/zoom/2)':"
            "d=90:s=1080x1920:fps=30,"
            "eq=contrast=1.05:saturation=1.08:brightness=0.01,"
            "setsar=1,format=yuv420p"
        )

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
        "".join(
            "file '" + str(p.resolve()) + "'\n"
            for p in clips
        )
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
