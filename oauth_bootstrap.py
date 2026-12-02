import json, base64
from google_auth_oauthlib.flow import InstalledAppFlow
flow = InstalledAppFlow.from_client_secrets_file(
    "client_secret.json",
    ["https://www.googleapis.com/auth/youtube.upload"]
)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
data = {
    "token": creds.token, "refresh_token": creds.refresh_token,
    "token_uri": creds.token_uri, "client_id": creds.client_id,
    "client_secret": creds.client_secret, "scopes": creds.scopes
}
print(base64.b64encode(json.dumps(data).encode()).decode())
