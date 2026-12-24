"""Makes the sample sales pitch with two Bulbul voices. Run from the project folder: python sample/make_pitch.py"""
import asyncio
import base64
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from pakka import make_client

AGENT, CUSTOMER = "tarun_hi_sales", "ritu_hi_conversation"
LINES = [
    (AGENT, "नमस्ते मैडम, मैं आपके bank से आया हूँ। एक बहुत बढ़िया savings plan है आपके लिए।"),
    (CUSTOMER, "अच्छा, बताइए।"),
    (AGENT, "मैडम, हर साल पचास हज़ार रुपये भरने हैं, और family को पाँच लाख का life cover भी मिलता है।"),
    (CUSTOMER, "और return कितना मिलेगा?"),
    (AGENT, "पूरा बारह percent guaranteed return मैडम, बिल्कुल fixed deposit जैसा safe।"),
    (CUSTOMER, "अगर बीच में पैसों की ज़रूरत पड़ी तो?"),
    (AGENT, "कोई tension नहीं, पैसा आप कभी भी निकाल सकते हैं। कोई lock-in नहीं है।"),
    (AGENT, "और इसमें hospital का खर्चा भी cover हो जाता है।"),
    (CUSTOMER, "ठीक है, मैं सोचकर बताती हूँ।"),
]


async def main():
    client, out = make_client(), Path(__file__).parent
    replies = await asyncio.gather(*(client.text_to_speech.convert(
        text=text, language_code="hi-IN", model="bulbul:v4-flash", speaker=voice, speech_sample_rate=24000)
        for voice, text in LINES))
    files = []
    for i, reply in enumerate(replies):
        files.append(out / f"_{i}.wav")
        files[-1].write_bytes(base64.b64decode(reply.audios[0]))
    inputs = [x for f in files for x in ("-i", str(f))]
    pads = "".join(f"[{i}]apad=pad_dur=1.3[a{i}];" for i in range(len(files)))
    joined = "".join(f"[a{i}]" for i in range(len(files)))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex",
                    f"{pads}{joined}concat=n={len(files)}:v=0:a=1", "-b:a", "96k", str(out / "pitch.mp3")], check=True)
    for f in files:
        f.unlink()

asyncio.run(main())
