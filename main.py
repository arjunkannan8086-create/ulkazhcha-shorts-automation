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
            raise ValueError(
                "Gemini response is missing: " + key
            )
