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

# Keep source images unique within each generated Short.
USED_COMMONS_IMAGES = set()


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

        "Return ONLY valid JSON. Do not use Markdown code fences. "
        "Do not include explanations outside the JSON. "

        "Required JSON keys: "
        "title (under 65 characters), "
        "description (2 sentences and relevant hashtags), "
        "narration (90-100 spoken words), "
        "scenes (exactly 14 objects), "
        "fact_check_notes (array). "

        "Each scene must contain search and caption. "

        "Divide the narration into 14 chronological visual moments. "
        "Every scene must illustrate a different specific moment. "

        "Each search must be a detailed Wikimedia Commons image search phrase. "
        "Use specific subjects, actions and environments. "

        "Prefer clear medium shots and wide shots. "
        "Show the complete main subject. "
        "Never request split screens, collages, montages, "
        "contact sheets or multi-panel images. "

        "Do not repeat visual concepts between scenes. "
        "Captions should be short, preferably 2-6 words. "

        "Make it a mini-documentary story with a strong opening hook "
        "and a memorable conclusion. "

        "Avoid invented statistics, fake quotations, medical advice "
        "and unsupported claims. "

        "IMPORTANT: Escape all quotation marks, backslashes and "
        "line breaks correctly inside JSON strings."
    )

    raw = model.generate_content(prompt).text.strip()

    # Remove Markdown code fences if Gemini adds them.
    raw = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        raw,
        flags=re.IGNORECASE
    ).strip()

    # Extract the JSON object if extra text appears around it.
    start = raw.find("{")
    end = raw.rfind("}")

    if start == -1 or end == -1 or end <= start:
        raise ValueError("Gemini did not return a valid JSON object.")

    raw = raw[start:end + 1]

    try:
        story = json.loads(raw)
    except json.JSONDecodeError:
        # Allow unescaped control characters inside generated strings.
        story = json.loads(raw, strict=False)

    required_keys = [
        "title",
        "description",
        "narration",
        "scenes",
        "fact_check_notes"
    ]

    for key in required_keys:
        if key not in story:
            raise ValueError("Gemini response is missing: " + key)

    if len(story["scenes"]) != 14:
        raise ValueError(
            "Gemini must generate exactly 14 visual scenes."
        )

    for index, scene in enumerate(story["scenes"]):
        if not scene.get("search") or not scene.get("caption"):
            raise ValueError(
                f"Scene {index + 1} is missing search or caption."
            )

    print("Story generated successfully:", story["title"])

    return story

def commons_image(query, number):
    """
    Find a distinct, reusable Wikimedia Commons image.
    Search the detailed scene phrase first, then progressively simpler
    scene-specific terms so a long Gemini prompt does not block the run.
    """
    headers = {
        "User-Agent": "ULKAZHCHA educational video project/1.0 (image sourcing)"
    }

    # Build sensible fallback searches from the scene prompt.
    cleaned = re.sub(r"[^a-zA-Z0-9\s-]", " ", query.lower())
    words = [w for w in cleaned.split() if len(w) > 2]
    stop_words = {
        "the", "and", "with", "from", "into", "show", "showing",
        "close", "shot", "view", "image", "photo", "photograph",
        "human", "person", "people", "environment", "lighting",
        "light", "dark", "camera", "background", "detailed"
    }
    useful = [w for w in words if w not in stop_words]

    search_terms = [
        query,
        " ".join(useful[:7]),
        " ".join(useful[:4]),
        " ".join(useful[:3]),
    ]

    # Common alternate terms for educational/scientific visual subjects.
    # These are search fallbacks only; the returned title is still checked.
    if any(term in cleaned for term in ("goosebump", "goose bump", "piloerection")):
        search_terms.extend([
            "goosebumps human skin",
            "piloerection skin",
            "human skin hair follicles",
            "human skin close up"
        ])

    search_terms.extend([
        " ".join(useful[:5]) + " photograph",
        " ".join(useful[:5]) + " illustration"
    ])

    # Remove empty and duplicate searches while preserving order.
    search_terms = list(dict.fromkeys(
        term.strip() for term in search_terms if term.strip()
    ))

    rejected_terms = (
        "collage", "montage", "diptych", "triptych",
        "contact sheet", "split screen", "split-screen",
        "side by side", "comparison chart", "thumbnail sheet"
    )
    allowed_mimes = {
        "image/jpeg", "image/png", "image/webp"
    }

    for search_term in search_terms:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": search_term,
            "gsrnamespace": 6,
            "gsrlimit": 50,
            "prop": "imageinfo",
            "iiprop": "url|mime|extmetadata",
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
            pages = response.json().get("query", {}).get("pages", {}).values()
        except (requests.RequestException, ValueError) as exc:
            print(f"Commons search failed for '{search_term}': {exc}")
            continue

        for page in pages:
            title = page.get("title", "")
            title_check = title.lower()

            if any(term in title_check for term in rejected_terms):
                continue

            info = (page.get("imageinfo") or [{}])[0]
            url = info.get("thumburl") or info.get("url")
            mime_type = info.get("mime", "").lower()

            if not url or mime_type not in allowed_mimes:
                continue

            meta = info.get("extmetadata", {})
            license_name = meta.get("LicenseShortName", {}).get("value")
            license_url = meta.get("LicenseUrl", {}).get("value", "")
            if not license_name:
                continue

            artist = meta.get("Artist", {}).get("value", "Artist not listed")
            image_id = page.get("pageid")

            if not image_id or image_id in USED_COMMONS_IMAGES:
                continue

            try:
                image_response = requests.get(
                    url,
                    headers=headers,
                    timeout=40
                )
                image_response.raise_for_status()

                content_type = image_response.headers.get(
                    "content-type", ""
                ).split(";")[0].lower()

                if content_type not in allowed_mimes:
                    continue

                # Validate that the downloaded bytes are a readable image.
                from io import BytesIO
                with Image.open(BytesIO(image_response.content)) as check_image:
                    check_image.verify()

                extension = {
                    "image/jpeg": ".jpg",
                    "image/png": ".png",
                    "image/webp": ".webp"
                }[content_type]

                path = OUT / f"source_{number}{extension}"
                path.write_bytes(image_response.content)
                USED_COMMONS_IMAGES.add(image_id)

                artist = re.sub(r"<[^>]+>", "", artist)
                license_name = re.sub(r"<[^>]+>", "", license_name)
                credit = (
                    f"{title} | {license_name} | {artist} | {license_url}"
                )

                print(
                    f"Scene {number + 1}: "
                    f"matched using '{search_term}' -> {title}"
                )
                return path, credit

            except (requests.RequestException, OSError, ValueError) as exc:
                print(f"Skipped unreadable Commons image '{title}': {exc}")
                continue

    raise RuntimeError(
        "No unique licensed Wikimedia Commons image found for scene: "
        + query
        + ". Add a more searchable visual description or review this scene."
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

    video_id = result.get("id", "")

    (OUT / "upload.txt").write_text(
        "video_id=" + video_id + "\n",
        encoding="utf-8"
    )

    print("YOUTUBE_UPLOAD_SUCCESS")
    print("YouTube video ID:", video_id)
    print("YouTube Studio:", "https://studio.youtube.com/video/" + video_id + "/edit")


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
