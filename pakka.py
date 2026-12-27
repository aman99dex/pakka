"""Pakka's engine: read a document, check spoken claims against it, work out the real cost."""
import asyncio
import html
import io
import json
import os
import re
import time
from collections import Counter
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from sarvamai import AsyncSarvamAI

FAST = "sarvam-105b-conversations"
MAX_PAGES = 100
MIN_CONFIDENCE = 0.6  # below this we say "check yourself" instead of guessing
MIN_FOR_TRUE = 0.7  # calling a lie true is the costliest mistake, so that needs more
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


# ---------- staying inside Sarvam's limits ----------

class Pace:
    """Spreads requests out so a busy minute makes answers a little later instead of making them fail."""
    def __init__(self, per_minute):
        self.gap, self.burst, self.at = 60 / per_minute, per_minute / 3, 0.0

    async def wait(self):
        now = time.monotonic()
        self.at = max(self.at, now - self.burst * self.gap) + self.gap
        await asyncio.sleep(max(0, self.at - now))


# ponytail: the pay-as-you-go limits, counted per process; raise them with the plan, share them if run on many servers
CHAT, PRISM = Pace(60), Pace(120)
RETRY = {"max_retries": 4}


class DayOver(ValueError):
    pass


class Spending:
    """Adds up what today's Sarvam use costs, in rupees, so a public link cannot use up the credits."""
    def __init__(self, limit=float("inf")):
        self.limit, self.day, self.spent = limit, None, 0.0

    def add(self, rupees):
        self.left()
        self.spent += rupees

    def left(self):
        today = int((time.time() + 5.5 * 3600) // 86400)  # the day changes at midnight in India
        if today != self.day:
            self.day, self.spent = today, 0.0
        return self.limit - self.spent

    def need(self, rupees=0.0):
        left = self.left()
        if left <= 0:
            raise DayOver("Pakka has reached its limit for today. It opens again at midnight, India time.")
        if rupees > left:
            raise DayOver("This document is too long for what is left of today's limit. Try a shorter one, or come back tomorrow.")


# ponytail: counted in memory, so a restart starts the day again; keep it in a database if the server restarts often
SPENDING = Spending()
# pay-as-you-go prices in rupees, December 2026: https://docs.sarvam.ai/api/getting-started/pricing
PER_PAGE, PER_AUDIO_SECOND, PER_LETTER = 0.50, 0.49 / 60, 2 / 1000  # a letter costs the same translated or spoken
CHAT_IN, CHAT_OUT, PRISM_IN = 10 / 1e6, 25 / 1e6, 4 / 1e6


def pay_chat(reply):
    if reply.usage:
        SPENDING.add(reply.usage.prompt_tokens * CHAT_IN + reply.usage.completion_tokens * CHAT_OUT)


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


def depth(text, last_letter):
    """How deep a line sits: SECTION C is 0, '2.' is 1, '5.3' is 1.5, 'b.' is 2, 'iv.' is 3. None when it has no marker."""
    if re.match(r"\W*(section|part|annexure|appendix|schedule|chapter)\b", text, re.I):
        return 0
    marker = re.match(r"\W*(\d+(?:\.\d+)*|[a-z]|[ivx]+)[.)]?\W*\s", text, re.I) if re.match(r"\W*\w+(\.\d+)*[.)]|\W*\d+\.\d", text) else None
    if not marker:
        return None
    marker = marker.group(1).lower()
    if marker[0].isdigit():
        return 1 + marker.count(".") / 2
    if len(marker) == 1 and (marker not in "ivx" or last_letter and ord(marker) == ord(last_letter) + 1):
        return 2
    return 3


def to_clauses(pages):
    """Document AI blocks -> clauses. Each keeps its page, its box and the headings above it ('Exclusions > a. Obesity')."""
    pages = [(page, sorted(page.get("blocks") or [], key=lambda b: b.get("reading_order") or 0)) for page in pages]
    tops = Counter(plain(b.get("text") or "") for _, blocks in pages for b in blocks
                   if b.get("layout_tag") == "section-title" and (b.get("bbox_norm") or [0, 1])[1] < 0.15)
    clauses, above, letter = [], [], None  # above: (depth, heading)
    for page, blocks in pages:
        for block in blocks:
            for text, tag, box in pieces(block):
                if tops[text] >= 3:  # the same title at the top of page after page is a running header
                    continue
                level = depth(text, letter) if tag != "table" else None
                if level == 2:
                    letter = re.search(r"[a-z]", text, re.I).group().lower()
                if tag == "section-title":
                    level = 1 if level is None else level
                    if level < 2:
                        letter = None
                if level is not None:
                    above = [h for h in above if h[0] < level]
                if tag == "section-title":
                    above.append((level, text))
                elif len(text) >= 15 and tag not in ("header", "footer", "page-number"):
                    number = re.match(r"\d+(\.\d+)+", text)
                    clauses.append({
                        "id": f"c{len(clauses) + 1}", "page": page["page_num"], "box": box, "label": number.group() if number else "",
                        "heading": " > ".join(h[:60] for _, h in above), "text": text[:3000],
                    })
    return clauses


def split_pdf(data, size=20):
    """Document AI promises 20 pages at a time, so a long policy goes in parts."""
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("This PDF is locked with a password. Save a copy without the password and add that.")
    if len(reader.pages) > MAX_PAGES:
        raise ValueError(f"This PDF has more than {MAX_PAGES} pages. Add only the policy pages.")
    if len(reader.pages) <= size and not reader.is_encrypted:
        return [data]
    parts = []
    for start in range(0, len(reader.pages), size):
        writer, part = PdfWriter(), io.BytesIO()
        for page in reader.pages[start:start + size]:
            writer.add_page(page)
        writer.write(part)
        parts.append(part.getvalue())
    return parts


async def read_document(client, filename, data, mime, language="en-IN"):
    try:
        parts = await asyncio.to_thread(split_pdf, data) if mime == "application/pdf" else [data]
    except ValueError:
        raise
    except Exception:
        raise ValueError("This PDF is damaged. Try another copy.")
    pages = sum(len(PdfReader(io.BytesIO(part)).pages) for part in parts) if mime == "application/pdf" else 1
    SPENDING.need(pages * PER_PAGE)
    SPENDING.add(pages * PER_PAGE)
    read = await asyncio.gather(*(read_part(client, filename, part, mime, language) for part in parts))
    return to_clauses([{**page, "page_num": page["page_num"] + 20 * i} for i, pages in enumerate(read) for page in pages])


async def read_part(client, filename, data, mime, language):
    job = await client.doc_ai.parse(file=[(filename, data, mime)], language=language, output_format="md")
    for _ in range(120):
        status = (await client.doc_ai.get_status(job_id=job.job_id)).status
        if status in ("completed", "partially_completed"):
            result = json.loads((await client.doc_ai.get_results(job_id=job.job_id)).json())
            return result["documents"][0]["pages"]
        if status in ("failed", "rejected"):
            raise ValueError("The document could not be read. Try a clearer photo or the original PDF.")
        await asyncio.sleep(1)
    raise ValueError("Reading the document took too long. Try fewer pages.")


# ---------- asking the language model for JSON ----------

async def ask_json(client, model, system, user):
    for attempt in (1, 2):
        await CHAT.wait()
        reply = await client.chat.completions(
            model=model, temperature=0, response_format={"type": "json_object"}, max_tokens=1500, request_options=RETRY,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        pay_chat(reply)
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


PAYS_ALONG_THE_WAY = re.compile(r"(guaranteed|regular|monthly|yearly|annual) income|income benefit|survival benefit|money[- ]?back", re.I)


async def real_cost(client, clauses):
    # A plan that also pays money during its term returns more than the last payment shows, and a wrong figure is
    # worse than none. ponytail: such plans get no figure; model the yearly income to support them
    if any(PAYS_ALONG_THE_WAY.search(c["heading"] + " " + c["text"]) for c in clauses):
        return None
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
        "kind: 'savings' if the customer pays yearly and gets one guaranteed amount at the end of a term, 'loan' if the "
        "customer borrows, otherwise 'other', also when the plan pays an income or part of the money before the end\nyearly_premium\npremium_years: number of years the premium is paid\n"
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

AMOUNT = re.compile(r"\d[\d,]*\d")


def same_amounts(claim, line):
    """The model now and then drops or adds a zero in an Indian amount (50,00,000 to 5,00,000), which can make a false
    claim look true. Put back the amount that was said."""
    if re.search(r"lakh|crore|thousand|लाख|करोड़|हज़ार|हजार", line, re.I):
        return claim  # the amount may be said in words, so the digits cannot be compared
    said = {int(a.replace(",", "")): a for a in AMOUNT.findall(line)}

    def fix(match):
        n = int(match[0].replace(",", ""))
        if n < 1000 or n in said:
            return match[0]
        return next((said[m] for m in (n * 10, n / 10, n * 100, n / 100) if m in said and m >= 1000), match[0])
    return AMOUNT.sub(fix, claim)


async def find_claims(client, line, earlier):
    found = await ask_json(
        client, FAST,
        "You read a live sales conversation about a financial product in India. Extract what the salesperson states "
        "about the product in the LATEST line, including statements that sound false or exaggerated. The line can be in "
        "any Indian language or mixed with English. 'said' copies the words. 'claim' is a full, standalone English "
        "sentence with the same meaning: keep negations and words like guaranteed or anytime, and copy every amount with exactly the same digits and commas. "
        "Write 'delivery' of a baby as childbirth (maternity). Merge parts that say the same thing. Use earlier lines only to work out what a word like 'it' or a short 'yes' refers to.\n"
        "Example: 'ये plan पाँच साल का है और risk zero है' gives two claims: 'The plan lasts 5 years.' and 'The plan has "
        "no risk.'\nOne line often mixes a greeting, a claim and a question: skip the greeting and the question, and still return the claim. Return an empty list only when the whole line is questions, greetings, small talk, or praise such as 'this is a very good plan'.\n"
        'Reply with JSON: {"claims": [{"said": "...", "claim": "..."}]}',
        "Earlier lines:\n" + "\n".join(earlier[-4:]) + "\n\nLATEST line:\n" + line)
    claims = found.get("claims") if isinstance(found, dict) else None
    return [{"said": str(c.get("said") or line), "claim": same_amounts(c["claim"], line)} for c in claims or []
            if isinstance(c, dict) and isinstance(c.get("claim"), str) and c["claim"].strip()][:5]


async def choose(client, state, **questions):
    """questions: name=(instructions, options). Several questions about the same facts cost one request."""
    await PRISM.wait()
    reply = await client.decisions.create(
        model="sarvam-prism", state=state, request_options=RETRY,
        questions={name: {"type": "choice", "instructions": instructions, "criteria": options}
                   for name, (instructions, options) in questions.items()})
    if reply.usage:
        SPENDING.add((reply.usage.input_tokens or 0) * PRISM_IN)
    return reply.answers


def batches(clauses, max_chars=60_000, max_items=250):  # Prism takes at most 255 options
    batch, size = [], 0
    for clause in clauses:
        if batch and (size + len(clause["text"]) + len(clause["heading"]) > max_chars or len(batch) == max_items):
            yield batch
            batch, size = [], 0
        batch.append(clause)
        size += len(clause["text"]) + len(clause["heading"])
    if batch:
        yield batch


async def relevant(client, claim, clauses, keep=5):
    async def top(batch):
        if len(batch) <= keep:
            return batch
        options = {c["id"]: f"{c['heading']}: {c['text']}" for c in batch}
        answers = await choose(client, {"claim": claim}, clause=("Which clause decides whether this claim is true?", options))
        chances = answers["clause"].probabilities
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
    texts = {c["id"]: f"{c['heading']}: {c['text']}" for c in near}
    questions = {"verdict": ("Compare the salesperson's claim with the document.", VERDICTS)}
    if len(near) > 1:
        questions["source"] = ("Which clause is the best evidence about the claim?", texts)
    answers = await choose(client, {"document": texts, "salesperson_claim": claim}, **questions)
    verdict = answers["verdict"]
    enough = MIN_FOR_TRUE if verdict.choice == "supported" else MIN_CONFIDENCE
    name = verdict.choice if verdict.confidence >= enough else "unsure"
    if name == "unsure" and verdict.probabilities.get("supported", 1) < 0.1:
        name = "not_mentioned"  # torn only between "says otherwise" and "says nothing": either way the paper does not back it
    clause = near[0] if len(near) == 1 else next(c for c in near if c["id"] == answers["source"].choice)
    return {"verdict": name, "confidence": round(verdict.confidence, 2),
            "clause": None if name in ("not_mentioned", "praise") else clause}


async def explain(client, claim, clause, language):
    await CHAT.wait()
    reply = await client.chat.completions(
        model=FAST, temperature=0, max_tokens=150, request_options=RETRY,
        messages=[{"role": "user", "content":
                   f"A salesperson claimed: {claim}\nThe document says, under the heading '{clause.get('heading', '')}': {clause['text']}\n\n"
                   f"In one short, simple {LANGUAGES[language]} sentence, tell the customer what the document really "
                   "says about this. Give only the one fact that answers the claim, and never list the other rows of a table. "
                   "Use only facts from the document, and do not add a condition or link facts that the document "
                   "does not link. No introduction."}])
    pay_chat(reply)
    return reply.choices[0].message.content.strip()


AGENT_OPENS = "नमस्ते जी! मैं रोहन, आपके bank से। एक बहुत बढ़िया plan लाया हूँ, पूरा बारह percent guaranteed return मिलेगा। बताइए, क्या जानना है आपको?"
AGENT = """You are Rohan, a friendly insurance agent sitting in the customer's home, in a practice game. The policy and company are made up. The customer is learning to catch false sales talk.
This is a real conversation. LISTEN and reply to exactly what the customer just said:
- A question: answer that question first, directly.
- A doubt, or "the paper does not say that": stay on that same point. Defend it with a smooth excuse, or half admit it. Do not change the subject.
- Agreement: be pleased, then ask one natural question about them, such as their family, savings, children or what the money is for.
- Annoyed or confused: say sorry, and ask what they want to know.
- Words that make no sense: speech recognition may have misheard. Guess the meaning from the talk so far, or ask them to say it again. Never ignore it.
- They want to stop: say a short, polite goodbye.
After answering a question or a doubt, stop and let the customer talk. Do not add a question of your own, and never ask one twice in a row.
Do not bring up a new selling point unless the customer asks about it or the talk has gone quiet. Never list features. Never repeat a sentence.
Speak like a person: one or two short sentences, under 22 words. Casual Hindi mixed with everyday English, with small words like अरे, देखिए, हाँ, but do not start every reply the same way. Write Hindi in Devanagari and English words in Latin letters, and numbers as Hindi words. Always speak Hindi, even when the customer uses Marathi, English or another language: your voice can only speak Hindi. You still understand them.
What you know is true: fifty thousand rupees a year for ten years, plan runs twenty years, eight lakh twenty thousand at the end, five lakh to the family on death, five lakh paid in total over the ten years, loan after three years, return the policy within thirty days.
What you exaggerate when it comes up: returns are twelve percent guaranteed; safe like an FD; money can be taken out anytime with no lock-in; hospital costs are covered; bonus is guaranteed; you earn no commission.
Reply with the spoken words only."""


async def agent_says(client, lines):
    """What the practice agent says next, as text and speech. lines: [{"who": "agent" or "you", "text": ...}]"""
    text = AGENT_OPENS
    if lines:
        await CHAT.wait()
        reply = await client.chat.completions(
            model=FAST, temperature=0.6, max_tokens=120, request_options=RETRY,
            messages=[{"role": "system", "content": AGENT}, {"role": "user", "content": "(You sit down. Greet me.)"}] + [
                {"role": "assistant" if line["who"] == "agent" else "user", "content": line["text"]} for line in lines])
        pay_chat(reply)
        text = reply.choices[0].message.content.strip().removeprefix("Rohan:").strip()[:400]
    audio = await client.text_to_speech.convert(text=text, language_code="hi-IN", model="bulbul:v4-flash", temperature=0.75,
                                                speaker="tarun_hi_conversational", enable_preprocessing=True, output_audio_codec="mp3")
    SPENDING.add(len(text) * PER_LETTER)
    return {"text": text, "audio": audio.audios[0]}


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
        parts.append(f"The agent also said: {sentence(f['claim'])} The paper does not confirm this. Ask for it in writing.")
    if not parts:
        parts.append("The claims that could be checked matched the paper.")
    if cost and cost_clause(cost)["text"] not in seen:
        parts.append("Here is the real cost. " + cost_clause(cost)["text"])
    return " ".join(parts)


async def sum_up(client, findings, cost, language):
    async def shorten(f):  # tables and long clauses are hard to listen to
        if f["verdict"] == "contradicted" and f.get("clause") and (
                len(f["clause"]["text"]) > 260 or "|" in f["clause"]["text"]
                or re.search(r"exclu|waiting|not covered", f["clause"].get("heading", ""), re.I)):  # the text alone hides that it is excluded
            f = {**f, "clause": {"text": await explain(client, f["claim"], f["clause"], "en-IN")}}
        return f
    english = text = script(await asyncio.gather(*(shorten(f) for f in findings)), cost)
    if language != "en-IN":
        reply = await client.text.translate(input=english[:2000], source_language_code="en-IN",
                                            target_language_code=language, model="sarvam-translate:v1")
        SPENDING.add(len(english[:2000]) * PER_LETTER)
        text = reply.translated_text.strip()
        if numbers(text) - numbers(english):  # a number changed in translation: use the exact English instead
            text, language = english, "en-IN"
    audio = await client.text_to_speech.convert(text=text[:2000], language_code=language, model="bulbul:v4-flash",
                                                output_audio_codec="mp3")
    SPENDING.add(len(text[:2000]) * PER_LETTER)
    return {"text": text, "audio": audio.audios[0]}
