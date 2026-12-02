import os
import csv
import json
import re
import base64
import subprocess
import textwrap
import asyncio
from pathlib import Path

import requests
import edge_tts
import google.generativeai as genai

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
        raise RuntimeError(
            "Topic queue exhausted. Add more rows to topics.csv."
        )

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
        "Do not invent historical photographs or scientific evidence. "

        "VISUAL FRAMING: Choose clear images with the full main subject visible. "
        "Prefer medium shots, wide shots and complete objects over extreme "
        "close-ups or macro crops. "

        "Never request split screens, collages, montages, diptychs, "
        "contact sheets, side-by-side comparisons or multi-panel images. "

        "Each scene must be one single, coherent image with one clear "
        "visual focus."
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
    query + " illustration",
    query + " scientific illustration",
    query + " educational image",
    query + " museum photograph",
    "goosebumps on human arm",
    "human arm goose bumps",
    "goose bumps skin",
    "piloerection human skin",
    "human skin texture",
    "hair follicles human skin diagram",
    "human forearm skin photograph"
]

    for search_term in search_terms:

        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": search_term,
            "gsrnamespace": 6,
            "gsrlimit": 50,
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

                # Reject obvious multi-panel images.
                title_check = title.lower()

                rejected_terms = (
                    "collage",
                    "montage",
                    "diptych",
                    "triptych",
                    "contact sheet",
                    "split screen",
                    "split-screen",
                    "side by side",
                    "comparison chart"
                )

                if any(term in title_check for term in rejected_terms):
                    continue

                info = (page.get("imageinfo") or [{}])[0]

                                url = info.get("thumburl") or info.get("url")

                # Reject PDF files and other non-image files.
                mime_type = info.get("mime", "")

                if not mime_type.startswith("image/"):
                    continue

                if mime_type not in (
                    "image/jpeg",
                    "image/png",
                    "image/webp",
                    "image/gif"
                ):
                    continue

                meta = info.get("extmetadata", {})

                license_name = meta.get(
                    "LicenseShortName", {}
                ).get("value")

                artist = meta.get(
                    "Artist", {}
                ).get("value", "Artist not listed")

                image_id = (
                    page.get("pageid"),
                    url
                )

                # Reject images already used in this video.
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
    return ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        size
    )


def make_card(source, caption, number):

    # Preserve the complete source image.
    source_image = Image.open(source).convert("RGB")

    # Create a dark neutral background.
    im = Image.new("RGB", (W, H))

    pixels = im.load()

    for y in range(H):
        shade = int(18 + 17 * (y / H))

        for x in range(W):
            pixels[x, y] = (
                shade,
                shade + 2,
                shade + 5
            )

    # Fit the complete image inside the viewing area.
    # No cropping and no enlargement beyond the original size.
    source_image.thumbnail(
        (960, 1280),
        Image.Resampling.LANCZOS
    )

    x = (W - source_image.width) // 2

    y = 175 + (1280 - source_image.height) // 2

    im.paste(source_image, (x, y))

    draw = ImageDraw.Draw(im)

    # Channel label.
    draw.rounded_rectangle(
        (55, 55, 455, 135),
        radius=22,
        fill=(255, 205, 0)
    )

    draw.text(
        (78, 77),
        f"ULKAZHCHA  {number + 1}/14",
        font=font(28),
        fill="black"
    )

    # Dedicated caption area.
    draw.rounded_rectangle(
        (45, 1510, W - 45, 1855),
        radius=30,
        fill=(8, 10, 14)
    )

    lines = textwrap.wrap(
        caption.upper(),
        24
    )[:3]

    line_height = 78

    total_height = len(lines) * line_height

    y_text = 1680 - total_height // 2

    for line in lines:

        bbox = draw.textbbox(
            (0, 0),
            line,
            font=font(58),
            stroke_width=1
        )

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

    voice = os.getenv(
        "TTS_VOICE",
        "en-US-ChristopherNeural"
    )

    await edge_tts.Communicate(
        text,
        voice,
        rate="+3%"
    ).save(str(OUT / "voice.mp3"))


def render(cards):

    clips = []

    for i, card in enumerate(cards):

        clip = OUT / f"clip_{i}.mp4"

        # Static frame:
        # No zoom, no pan, and no cropping.
        vf = (
            "scale=1080:1920:flags=lanczos,"
            "setsar=1,"
            "format=yuv420p"
        )

        run([
            "ffmpeg",
            "-y",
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
        "ffmpeg",
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat),
        "-c", "copy",
        str(silent)
    ])

    final = OUT / "short.mp4"

    run([
        "ffmpeg",
        "-y",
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

    data = json.loads(
        base64.b64decode(
            os.environ["YOUTUBE_TOKEN_B64"]
        ).decode()
    )

    creds = Credentials.from_authorized_user_info(
        data,
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload"
        ]
    )

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())

    youtube = build(
        "youtube",
        "v3",
        credentials=creds
    )

    body = {
        "snippet": {
            "title": story["title"][:100],

            "description": (
                story["description"]
                + "\n\nImage credits are provided in the production artifact."
            ),

            "tags": [
                "human body facts",
                "science facts",
                "ULKAZHCHA",
                "shorts"
            ],

            "categoryId": "27"
        },

        "status": {
            "privacyStatus": os.getenv(
                "UPLOAD_PRIVACY",
                "private"
            ),

            "selfDeclaredMadeForKids": False
        }
    }

    result = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(
            str(video),
            mimetype="video/mp4",
            resumable=True
        )
    ).execute()

    (OUT / "upload.txt").write_text(
        "video_id=" + result.get("id", "") + "\n"
    )


def main():

    topic = get_topic()

    story = make_story(topic)

    (OUT / "story.json").write_text(
        json.dumps(
            story,
            indent=2,
            ensure_ascii=False
        )
    )

    (OUT / "fact_check_notes.txt").write_text(
        "\n".join(
            story.get("fact_check_notes", [])
        )
    )

    cards = []
    credits = []

    for i, scene in enumerate(story["scenes"][:14]):

        image, credit = commons_image(
            scene["search"],
            i
        )

        credits.append(credit)

        cards.append(
            make_card(
                image,
                scene["caption"],
                i
            )
        )

    (OUT / "credits.txt").write_text(
        "\n".join(credits)
    )

    asyncio.run(
        make_voice(story["narration"])
    )

    video = render(cards)

    upload(video, story)


if __name__ == "__main__":
    main()
