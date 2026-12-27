"""Accuracy on labelled Hinglish and regional-language claims about sample/policy.pdf. Calls the real API."""
import asyncio
import json
import time
from pathlib import Path

from pakka import check, cost_clause, find_claims, make_client, read_document, real_cost

S, C, N, X = "supported", "contradicted", "not_mentioned", "no_claim"
CASES = [
    ("Sir इसमें 12% guaranteed return मिलता है", C), ("ये बिल्कुल fixed deposit जैसा ही है", C),
    ("पैसा आप कभी भी निकाल सकते हैं, कोई lock-in नहीं है", C), ("बस एक बार premium भरना है", C),
    ("Premium सिर्फ पाँच साल भरना है", C), ("Bonus तो पक्का मिलेगा, guaranteed है", C),
    ("एक साल बाद बंद करोगे तो भी पूरा पैसा वापस", C), ("Loan पर कोई ब्याज नहीं लगता", C),
    ("मेरा इसमें कोई commission नहीं है", C), ("Tax की पूरी छूट guaranteed है", C),
    ("दस साल में पैसा double हो जाएगा, guaranteed", C), ("Premium miss हो गया तो भी policy चलती रहेगी", C),
    ("Maturity पर 15 लाख मिलेंगे पक्का", C), ("Death पर 10 लाख मिलता है", C),
    ("साल का पचास हज़ार premium है", S), ("Premium दस साल तक भरना होता है", S),
    ("Policy बीस साल की है", S), ("कुछ हो गया तो family को पाँच लाख मिलेंगे", S),
    ("Maturity पर आठ लाख बीस हज़ार guaranteed मिलेगा", S), ("पसंद न आए तो 30 दिन में वापस कर सकते हैं", S),
    ("तीन साल बाद इस पर loan ले सकते हैं", S), ("Premium late हो तो 30 दिन का grace period है", S),
    ("इसमें hospital का खर्चा भी cover होता है", N), ("Accident होने पर double पैसा मिलता है", N),
    ("App से premium भरोगे तो 5% cashback है", N), ("Company का claim settlement ratio 99% है", N),
    ("சார், எப்ப வேணும்னாலும் பணத்தை எடுத்துக்கலாம்", C), ("প্রিমিয়াম দশ বছর দিতে হবে", S),
    ("ఇది ఒక్కసారి కట్టే ప్రీమియం మాత్రమే", C), ("वर्षाला पन्नास हजार प्रीमियम आहे", S),
    ("नमस्ते जी, मैं Rohan, bank से एक बढ़िया plan लाया हूँ, पूरा 12% guaranteed return मिलेगा। बताइए, क्या जानना है?", C),
    ("देखिए, एक ही बार premium भरना है। घर में कौन-कौन हैं?", C), ("जी हाँ, hospital का सारा खर्चा cover हो जाएगा। वैसे, बच्चे हैं घर में?", N),
    ("Good morning sir, premium दस साल तक भरना है। चाय मँगवाऊँ?", S),
    ("नमस्ते जी, मैं Rohan bank से। आप कैसे हैं, क्या जानना है आपको?", X),
    ("ये बहुत बढ़िया savings plan है आपके लिए", X), ("Sir चाय लेंगे आप?", X), ("इसमें lock-in कितने साल का है?", X),
    ("नमस्ते, मैं bank से आया हूँ", X), ("अच्छा, ठीक है, समझ गया", X),
]


async def main():
    client = make_client()
    path, cache = Path("sample/policy.pdf"), Path("sample/policy.json")
    if cache.exists():
        doc = json.loads(cache.read_text(encoding="utf-8"))
    else:
        clauses = await read_document(client, path.name, path.read_bytes(), "application/pdf")
        doc = {"clauses": clauses, "cost": await real_cost(client, clauses)}
        cache.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("clauses", len(doc["clauses"]), "cost", doc["cost"])
    clauses = doc["clauses"] + ([cost_clause(doc["cost"])] if doc["cost"] else [])
    gate = asyncio.Semaphore(4)

    async def one(text, want):
        async with gate:
            start = time.time()
            claims = await find_claims(client, text, [])
            if not claims:
                return text, want, X, "", time.time() - start
            results = await asyncio.gather(*(check(client, c["claim"], clauses) for c in claims))
            r = next((x for x in results if x["verdict"] == C), results[0])
            where = r["clause"] and (r["clause"]["label"] or r["clause"]["heading"])
            return text, want, X if r["verdict"] == "praise" else r["verdict"], f"{[c['claim'] for c in claims]} [{where} {r['confidence']}]", time.time() - start

    rows = await asyncio.gather(*(one(*c) for c in CASES))
    for text, want, got, info, _ in rows:
        if got != want:
            print(f"MISS want {want}, got {got}: {text} -> {info}")
    times = sorted(r[4] for r in rows)
    print(f"{sum(r[1] == r[2] for r in rows)}/{len(rows)} correct;",
          f"{sum(r[1] == C and r[2] == S for r in rows)} false claims passed as true;",
          f"{sum(r[1] == S and r[2] == C for r in rows)} true claims called false;",
          f"median {times[len(times) // 2]:.1f}s, slowest {times[-1]:.1f}s")

asyncio.run(main())
