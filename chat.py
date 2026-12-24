import os
from pathlib import Path

from sarvamai import SarvamAI

# Load .env into the environment (utf-8-sig: Notepad may add a BOM)
for line in Path(__file__).with_name(".env").read_text(encoding="utf-8-sig").splitlines():
    name, sep, value = line.partition("=")
    if sep and value.strip():
        os.environ.setdefault(name.strip(), value.strip().strip("\"'"))

key = os.environ.get("SARVAM_API_KEY")
if not key:
    raise SystemExit("SARVAM_API_KEY is empty. Paste your key into .env first.")

client = SarvamAI(api_subscription_key=key)
response = client.chat.completions(
    model="sarvam-105b-conversations",
    messages=[{"role": "user", "content": "Say hello and introduce yourself in one sentence."}],
)
print(response.choices[0].message.content)
