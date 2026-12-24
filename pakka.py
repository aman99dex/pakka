"""Pakka's engine: read a document, check spoken claims against it, work out the real cost."""
import asyncio
import html
import json
import os
import re
from pathlib import Path

from sarvamai import AsyncSarvamAI

FAST = "sarvam-105b-conversations"
MIN_CONFIDENCE = 0.6  # below this we say "check yourself" instead of guessing
LANGUAGES = {
    "hi-IN": "Hindi", "en-IN": "English", "bn-IN": "Bengali", "ta-IN": "Tamil", "te-IN": "Telugu",
    "mr-IN": "Marathi", "gu-IN": "Gujarati", "kn-IN": "Kannada", "ml-IN": "Malayalam",
    "pa-IN": "Punjabi", "od-IN": "Odia",
}


def load_env():
    env = Path(__file__).with_name(".env")
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and value.strip():
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))
    if not os.environ.get("SARVAM_API_KEY"):
        raise SystemExit("SARVAM_API_KEY is empty. Paste your key into .env first.")


def make_client():
    load_env()
    return AsyncSarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"], timeout=60)


# ---------- reading the document ----------

def plain(text):
    text = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " | ", text)
    text = re.sub(r"</tr>\s*<tr[^>]*>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"^\s*\|?[\s:|-]{3,}\|?\s*$", "", text, flags=re.M)  # Markdown table rulers
    return re.sub(r"[ \t]*\n[ \t]*", "\n", re.sub(r"[ \t]+", " ", text)).strip(" #*\n")


def pieces(block):
    """Document AI sometimes returns a whole page as one block. Split it, sharing out the box by line count."""
    text = re.sub(r"\n(?=\s*\d+\.\d+\s)", "\n\n", block.get("text") or "")
    parts = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    box, tag = block.get("bbox_norm"), block.get("layout_tag") or ""
    if len(parts) < 2 or tag == "table":
        yield plain(block.get("text") or ""), tag, box
        return
    # ponytail: box heights are estimated from text length; good enough to point at the right lines
    lines = [sum(1 + len(row) // 95 for row in p.splitlines()) + 0.6 for p in parts]
    top, height = (box[1], box[3] - box[1]) if box else (0, 0)
    for part, size in zip(parts, lines):
        share = height * size / sum(lines)
        is_title = bool(re.match(r"\s*(#+ |\d+\.? )", part)) and len(part) < 80 and not part.rstrip().endswith(".")
        yield plain(part), "section-title" if is_title else tag, [box[0], top, box[2], top + share] if box else None
        top += share


def to_clauses(pages):
    """Document AI blocks -> clauses. Each keeps its page and its box, so the page can be highlighted."""
    clauses, heading = [], ""
    for page in pages:
        for block in sorted(page.get("blocks") or [], key=lambda b: b.get("reading_order") or 0):
            for text, tag, box in pieces(block):
                if tag == "section-title":
                    heading = text
                elif len(text) >= 15 and tag not in ("header", "footer", "page-number"):
                    number = re.match(r"\d+(\.\d+)+", text)
                    clauses.append({
                        "id": f"c{len(clauses) + 1}", "page": page["page_num"], "box": box,
                        "label": number.group() if number else "", "heading": heading, "text": text[:3000],
                    })
    return clauses


async def read_document(client, filename, data, mime, language="en-IN"):
    job = await client.doc_ai.parse(file=[(filename, data, mime)], language=language, output_format="md")
    for _ in range(120):
        status = (await client.doc_ai.get_status(job_id=job.job_id)).status
        if status in ("completed", "partially_completed"):
            result = json.loads((await client.doc_ai.get_results(job_id=job.job_id)).json())
            return to_clauses(result["documents"][0]["pages"])
        if status in ("failed", "rejected"):
            raise ValueError("The document could not be read. Try a clearer photo or the original PDF.")
        await asyncio.sleep(1)
    raise ValueError("Reading the document took too long. Try fewer pages.")


# ---------- asking the language model for JSON ----------

async def ask_json(client, model, system, user):
    for attempt in (1, 2):
        reply = await client.chat.completions(
            model=model, temperature=0, response_format={"type": "json_object"}, max_tokens=1500,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        try:
            return json.loads(reply.choices[0].message.content)
        except (json.JSONDecodeError, TypeError):
            if attempt == 2:
                raise ValueError("The language model gave an unreadable answer.")


# ---------- the real cost: the model finds the numbers, code does the maths ----------

def yearly_rate(flows):
    """Rate per period at which the cash flows net to zero (bisection). flows[i] happens at period i."""
    def value(rate):
        return sum(f / (1 + rate) ** i for i, f in enumerate(flows))
    low, high = -0.99, 10.0
    if value(low) * value(high) > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        if value(low) * value(mid) <= 0:
            high = mid
        else:
            low = mid
    return (low + high) / 2


def savings_cost(premium, pay_years, payout, payout_year):
    flows = [0.0] * (payout_year + 1)
    for year in range(pay_years):
        flows[year] -= premium
    flows[payout_year] += payout
    return {"kind": "savings", "you_pay": premium * pay_years, "you_get": payout, "years": payout_year, "pay_years": pay_years,
            "rate": yearly_rate(flows)}


def loan_cost(amount, emi, months, fees):
    monthly = yearly_rate([amount - fees] + [-emi] * months)
    return {"kind": "loan", "you_get": amount - fees, "you_pay": emi * months, "years": round(months / 12, 1), "pay_years": round(months / 12, 1),
            "rate": None if monthly is None else (1 + monthly) ** 12 - 1}


def numbers(text):
    """Every number printed in a text, in any Indian script: '₹8,20,000 and 3.2%' -> {820000.0, 3.2}"""
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    return {float(n.replace(",", "")) for n in found}


def as_number(value):
    """The model writes 9400 as a number or as text."""
    if isinstance(value, str):
        value = next(iter(numbers(value)), None) if len(numbers(value)) == 1 else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def in_document(number, text):
    """The model may only use numbers that are really printed in the document."""
    return float(number) in numbers(text)


async def real_cost(client, clauses):
    for _ in range(3):  # now and then the model garbles a field name, so a missing number earns another try
        kind, cost = await find_cost(client, clauses)
        if cost or kind not in ("savings", "loan"):
            return cost
    return None


async def find_cost(client, clauses):
    text = "\n".join(c["text"] for c in clauses)[:200_000]
    f = await ask_json(
        client, "sarvam-105b",
        "Copy numbers from a financial document. Use null for anything not printed. Never calculate or guess. "
        "Reply with one JSON object with exactly these keys, numbers without commas:\n"
        "kind: 'savings' if the customer pays yearly and gets a guaranteed amount at the end of a term, 'loan' if the "
        "customer borrows, otherwise 'other'\nyearly_premium\npremium_years: number of years the premium is paid\n"
        "guaranteed_payout: guaranteed amount paid at the end of the term, never the death benefit\n"
        "term_years: total length of the policy, after which the guaranteed amount is paid\n"
        "loan_amount\nemi: monthly instalment\nemi_months: number of instalments\n"
        "upfront_fees: total of processing and other fees taken at the start",
        text)
    f = {k: v if k == "kind" else as_number(v) for k, v in f.items()}
    needed = {"savings": ("yearly_premium", "premium_years", "guaranteed_payout", "term_years"),
              "loan": ("loan_amount", "emi", "emi_months")}.get(f.get("kind"))
    if not needed or any(not f.get(k) or f[k] <= 0 or not in_document(f[k], text) for k in needed):
        return f.get("kind"), None
    if f["kind"] == "savings":
        pay, end = int(f["premium_years"]), int(f["term_years"])
        cost = savings_cost(f["yearly_premium"], pay, f["guaranteed_payout"], end) if pay <= end <= 100 else None
    else:
        fees = f.get("upfront_fees") or 0
        months = int(f["emi_months"])
        ok = months <= 600 and fees < f["loan_amount"] and (not fees or in_document(fees, text))
        cost = loan_cost(f["loan_amount"], f["emi"], months, fees) if ok else None
    return f["kind"], cost if cost and cost["rate"] is not None else None


def indian(n):
    """820000 -> 8,20,000"""
    head, tail = str(round(n))[:-3], str(round(n))[-3:]
    return re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," + tail if head else tail


def cost_clause(cost):
    """Our own calculation becomes one more clause, so a spoken '12% return' can be checked against it."""
    rate, years = f"{cost['rate'] * 100:.1f}%", f"{cost['years']:g}"
    text = (f"The customer pays Rs {indian(cost['you_pay'])} in total over the first {cost['pay_years']:g} years. The "
            f"guaranteed amount is Rs {indian(cost['you_get'])}, paid at the end of {years} years. "
            f"That is a guaranteed return of {rate} a year."
            if cost["kind"] == "savings" else
            f"After fees, the customer receives Rs {indian(cost['you_get'])} and repays Rs {indian(cost['you_pay'])} "
            f"over {years} years. That is a true interest rate of {rate} a year.")
    return {"id": "calc", "page": None, "box": None, "label": "", "heading": "Calculated from this document", "text": text}


# ---------- checking what was said ----------

async def find_claims(client, line, earlier):
    found = await ask_json(
        client, FAST,
        "You read a live sales conversation about a financial product in India. Extract what the salesperson states "
        "about the product in the LATEST line, including statements that sound false or exaggerated. The line can be in "
        "any Indian language or mixed with English. 'said' copies the words. 'claim' is a full, standalone English "
        "sentence with the same meaning: keep numbers, negations and words like guaranteed or anytime. Merge parts that "
        "say the same thing. Use earlier lines only to work out what a word like 'it' or a short 'yes' refers to.\n"
        "Example: 'ये plan पाँच साल का है और risk zero है' gives two claims: 'The plan lasts 5 years.' and 'The plan has "
        "no risk.'\nReturn an empty list when the line is a question, a greeting, small talk, or only praise such as 'this is a very good plan'.\n"
        'Reply with JSON: {"claims": [{"said": "...", "claim": "..."}]}',
        "Earlier lines:\n" + "\n".join(earlier[-4:]) + "\n\nLATEST line:\n" + line)
    claims = found.get("claims") if isinstance(found, dict) else None
    return [{"said": str(c.get("said") or line), "claim": c["claim"]} for c in claims or []
            if isinstance(c, dict) and isinstance(c.get("claim"), str) and c["claim"].strip()][:5]


async def choose(client, state, instructions, options):
    reply = await client.decisions.create(
        model="sarvam-prism", state=state,
        questions={"q": {"type": "choice", "instructions": instructions, "criteria": options}})
    return reply.answers["q"]


def batches(clauses, max_chars=36_000, max_items=200):
    batch, size = [], 0
    for clause in clauses:
        if batch and (size + len(clause["text"]) > max_chars or len(batch) == max_items):
            yield batch
            batch, size = [], 0
        batch.append(clause)
        size += len(clause["text"])
    if batch:
        yield batch


async def relevant(client, claim, clauses, keep=5):
    async def top(batch):
        if len(batch) <= keep:
            return batch
        options = {c["id"]: f"{c['heading']}: {c['text']}" for c in batch}
        answer = await choose(client, {"claim": claim}, "Which clause decides whether this claim is true?", options)
        chances = answer.probabilities
        return sorted(batch, key=lambda c: -chances.get(c["id"], 0))[:keep]
    found = [c for group in await asyncio.gather(*(top(b) for b in batches(clauses))) for c in group]
    return found if len(found) <= keep else await relevant(client, claim, found, keep)


VERDICTS = {
    "supported": "The document clearly confirms the claim",
    "contradicted": "The document says something different, or shows the claim is false or misleading",
    "not_mentioned": "The document says nothing that confirms or denies the claim",
    "praise": "Only an introduction, praise or opinion, with no fact that could be checked",
}


async def check(client, claim, clauses):
    near = await relevant(client, claim, clauses)
    state = {"document": {c["id"]: f"{c['heading']}: {c['text']}" for c in near}, "salesperson_claim": claim}
    verdict, source = await asyncio.gather(
        choose(client, state, "Compare the salesperson's claim with the document.", VERDICTS),
        choose(client, state, "Which clause is the best evidence about the claim?",
               {c["id"]: f"{c['heading']}: {c['text']}" for c in near}) if len(near) > 1 else asyncio.sleep(0))
    name = verdict.choice if verdict.confidence >= MIN_CONFIDENCE else "unsure"
    clause = near[0] if len(near) == 1 else next(c for c in near if c["id"] == source.choice)
    return {"verdict": name, "confidence": round(verdict.confidence, 2),
            "clause": None if name in ("not_mentioned", "praise") else clause}


async def explain(client, claim, clause, language):
    reply = await client.chat.completions(
        model=FAST, temperature=0, max_tokens=150,
        messages=[{"role": "user", "content":
                   f"A salesperson claimed: {claim}\nThe document says: {clause['text']}\n\n"
                   f"In one short, simple {LANGUAGES[language]} sentence, tell the customer what the document really "
                   "says about this. Use only facts from the document, and do not add a condition or link facts that the document "
                   "does not link. No introduction."}])
    return reply.choices[0].message.content.strip()


def script(findings, cost):
    """The spoken summary in English, written by code from checked facts only."""
    def sentence(text):
        text = re.sub(r"^\d+(\.\d+)+\s*", "", text.strip())
        return text if text.endswith((".", "!", "?")) else text + "."
    parts, seen = [], set()
    for f in [f for f in findings if f["verdict"] == "contradicted" and f.get("clause")][:4]:
        paper = sentence(f["clause"]["text"])
        parts.append(f"The agent said: {sentence(f['claim'])}")
        parts.append("This does not match the paper either." if paper in seen else f"But the paper says: {paper}")
        seen.add(paper)
    for f in [f for f in findings if f["verdict"] == "not_mentioned"][:3]:
        parts.append(f"The agent also said: {sentence(f['claim'])} This is not written in the paper. Ask for it in writing.")
    if not parts:
        parts.append("The claims that could be checked matched the paper.")
    if cost and cost_clause(cost)["text"] not in seen:
        parts.append("Here is the real cost. " + cost_clause(cost)["text"])
    return " ".join(parts)


async def sum_up(client, findings, cost, language):
    async def shorten(f):  # tables and long clauses are hard to listen to
        if f["verdict"] == "contradicted" and f.get("clause") and (
                len(f["clause"]["text"]) > 260 or "|" in f["clause"]["text"]):
            f = {**f, "clause": {"text": await explain(client, f["claim"], f["clause"], "en-IN")}}
        return f
    english = text = script(await asyncio.gather(*(shorten(f) for f in findings)), cost)
    if language != "en-IN":
        reply = await client.text.translate(input=english[:2000], source_language_code="en-IN",
                                            target_language_code=language, model="sarvam-translate:v1")
        text = reply.translated_text.strip()
        if numbers(text) - numbers(english):  # a number changed in translation: use the exact English instead
            text, language = english, "en-IN"
    audio = await client.text_to_speech.convert(text=text[:2000], language_code=language, model="bulbul:v4-flash",
                                                output_audio_codec="mp3")
    return {"text": text, "audio": audio.audios[0]}
