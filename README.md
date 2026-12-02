# ULKAZHCHA cloud Shorts starter

This starter automates draft creation and private YouTube uploads using GitHub Actions.
It uses Gemini free-tier API (draft script), Wikimedia Commons (still images), Edge TTS (voice), FFmpeg/Pillow (render), and YouTube Data API (upload).

It is not text-to-video generation. It creates a vertical narrated image-motion Short. Free tiers and third-party services can change. Review every video before publishing.

## Setup
1. Create a PUBLIC GitHub repo and upload this folder.
2. Create a Gemini API key at https://aistudio.google.com/app/apikey.
3. Enable YouTube Data API v3 in Google Cloud Console and create an OAuth Desktop client.
4. Download the OAuth client JSON as `client_secret.json`.
5. Locally run `pip install google-auth-oauthlib google-api-python-client` then `python oauth_bootstrap.py`.
6. Sign in to the channel's Google account. Copy the printed base64 token.
7. Add GitHub Actions secrets `GEMINI_API_KEY` and `YOUTUBE_TOKEN_B64`.
8. Keep `UPLOAD_PRIVACY` as `private` in the workflow while testing.
9. Actions -> ULKAZHCHA Shorts -> Run workflow. Review the private upload and the artifact.
10. Add more topics to `topics.csv`.

Never commit API keys, `client_secret.json`, or refresh tokens. Revoke exposed credentials immediately.

Scheduled runs: 09:00 and 20:00 India time. GitHub cron can be delayed.
Wikimedia files have individual licenses; check `output/credits.txt`.
Gemini free-tier model access and rate limits may change. Edge TTS is an unofficial online service and is not guaranteed.
YouTube monetization rules prohibit repetitive, mass-produced content with little original value. Add your own editorial judgment and distinct storytelling.
