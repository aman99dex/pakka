"""Pakka's web server. It keeps nothing: the browser holds the document's clauses and sends them back when needed."""
import asyncio
import base64
import json
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sarvamai import RealtimeAudioInput, RealtimeEnd

from pakka import (LANGUAGES, PER_AUDIO_SECOND, SPENDING, DayOver, agent_says, check, cost_clause, explain, find_claims, make_client,
                   read_document, real_cost, sum_up)

HERE = Path(__file__).parent
TYPES = {"application/pdf", "image/jpeg", "image/png"}
MAX_UPLOAD = 20 * 1024 * 1024
MAX_SECONDS = 15 * 60
MAX_LIVE = 4  # conversations at once that fit in Sarvam's 60 language-model requests a minute
live = set()
log = logging.getLogger("uvicorn.error")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
client = make_client()
SPENDING.limit = float(os.environ.get("DAILY_RUPEES", 60))

# ponytail: per-visitor limits, kept per process; use a shared store if run on many servers
uses = defaultdict(deque)


def allow(ip, action, limit, per=3600):
    seen, now = uses[ip, action], time.time()
    while seen and seen[0] < now - per:
        seen.popleft()
    if len(seen) >= limit:
        return False
    seen.append(now)
    return True


def clean_clauses(value):
    """The clauses come back from the browser, so check their shape and size."""
    if not isinstance(value, list) or not 0 < len(value) <= 1500:
        raise ValueError("Add a document first.")
    clauses = [{"id": str(c["id"])[:20], "page": c.get("page"), "box": c.get("box"), "label": str(c.get("label") or "")[:20],
                "heading": str(c.get("heading") or "")[:300], "text": str(c["text"])[:3000]} for c in value]
    if sum(len(c["text"]) for c in clauses) > 400_000:
        raise ValueError("This document is too long.")
    return clauses


def clean_cost(cost):
    if not cost:
        return None
    return {"kind": "loan" if cost["kind"] == "loan" else "savings",
            **{k: float(cost[k]) for k in ("you_pay", "you_get", "years", "pay_years", "rate")}}


@app.get("/")
def home():
    return FileResponse(HERE / "static/index.html")


@app.get("/sample")
def sample(paper: str = "english"):
    name = "policy-hindi.json" if paper == "hindi" else "policy.json"
    return JSONResponse(json.loads((HERE / "sample" / name).read_text(encoding="utf-8")))


@app.post("/agent")
async def agent(request: Request):
    try:
        SPENDING.need()
    except DayOver as error:
        raise HTTPException(429, str(error))
    if not allow(request.client.host, "agent", 80):
        raise HTTPException(429, "You have talked to the agent many times this hour. Try again later.")
    try:
        lines = [{"who": "agent" if line["who"] == "agent" else "you", "text": str(line["text"])[:500]}
                 for line in (await request.json())["lines"][-20:]]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "The request was not valid.")
    try:
        return await agent_says(client, lines)
    except Exception:
        log.exception("the agent could not answer")
        raise HTTPException(502, "The agent could not answer. Say that again.")


@app.post("/document")
async def document(request: Request, file: UploadFile = File(...), language: str = Form("en-IN")):
    if file.content_type not in TYPES:
        raise HTTPException(400, "Use a PDF, JPG or PNG file.")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(400, "This file is over 20 MB. Use a smaller one.")
    if language not in LANGUAGES:
        raise HTTPException(400, "Choose a language from the list.")
    if not allow(request.client.host, "document", 20):
        raise HTTPException(429, "You have added many documents this hour. Try again later.")
    suffix = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}[file.content_type]
    try:
        clauses = await read_document(client, f"document.{suffix}", data, file.content_type, language)
    except DayOver as error:
        raise HTTPException(429, str(error))
    except ValueError as error:
        raise HTTPException(422, str(error))
    except Exception:
        log.exception("reading a document failed")
        raise HTTPException(502, "The document could not be read. Try again, or try a clearer copy.")
    if not clauses:
        raise HTTPException(422, "No text was found. Try a clearer photo.")
    try:
        cost = await real_cost(client, clauses)
    except Exception:
        log.exception("working out the cost failed")
        cost = None
    return {"clauses": clauses, "cost": cost}


@app.post("/summary")
async def summary(request: Request):
    try:
        SPENDING.need()
    except DayOver as error:
        raise HTTPException(429, str(error))
    if not allow(request.client.host, "summary", 30):
        raise HTTPException(429, "Too many summaries this hour. Try again later.")
    try:
        body = await request.json()
        findings = [{"verdict": str(f["verdict"])[:20], "claim": str(f["claim"])[:400],
                     "clause": {"text": str(f["clause"]["text"])[:600], "heading": str(f["clause"].get("heading") or "")[:200]} if f.get("clause") else None}
                    for f in body["findings"][:40]]
        cost, language = clean_cost(body.get("cost")), body["language"]
        assert language in LANGUAGES
    except (ValueError, KeyError, TypeError, AssertionError):
        raise HTTPException(400, "The summary request was not valid.")
    try:
        return await sum_up(client, findings, cost, language)
    except Exception:
        log.exception("summary failed")
        raise HTTPException(502, "The summary could not be made. Try again.")


@app.websocket("/listen")
async def listen(ws: WebSocket):
    await ws.accept()
    lock, jobs, earlier = asyncio.Lock(), set(), []

    async def send(**message):
        async with lock:
            await ws.send_json(message)

    try:
        start = json.loads(await ws.receive_text())
        clauses, cost, language = clean_clauses(start.get("clauses")), clean_cost(start.get("cost")), start["language"]
        if language not in LANGUAGES:
            raise ValueError("Choose a language from the list.")
        SPENDING.need()
        if len(live) >= MAX_LIVE:
            raise ValueError("Pakka is busy with other conversations. Try again in a few minutes.")
        if not allow(ws.client.host, "listen", 20):
            raise ValueError("You have used Pakka many times this hour. Try again later.")
    except WebSocketDisconnect:
        return
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        await send(type="error", text=str(error) if type(error) in (ValueError, DayOver) else "Could not start listening.")
        return await ws.close()
    if cost:
        clauses.append(cost_clause(cost))
    live.add(ws)

    async def judge(number, line, before):
        try:
            async def one(index, claim):
                key = f"{number}-{index}"
                result = await check(client, claim["claim"], clauses)
                if result["verdict"] == "praise":
                    return
                await send(type="verdict", line=number, key=key, **claim, **result)
                if result["verdict"] == "contradicted":
                    await send(type="why", key=key, text=await explain(client, claim["claim"], result["clause"], language))

            async with asyncio.timeout(14):  # less than the wait after Stop, so a stuck check is always reported
                claims = await find_claims(client, line, before)
                await asyncio.gather(*(one(i, c) for i, c in enumerate(claims)))
            await send(type="checked", line=number)
        except (WebSocketDisconnect, RuntimeError):
            pass  # the browser left
        except Exception:
            log.exception("checking a line failed")
            await send(type="checked", line=number, failed=True)

    try:
        async with client.speech_to_text_realtime_streaming.connect(
                # the practice agent speaks Hindi only; guessing the language from a short answer goes wrong too often
                language_code="hi-IN" if start.get("practice") else "auto", model="saaras:v4", mode="codemix", stream_type="fast",
                sample_rate=16000, silence_duration_ms=600) as speech:

            async def from_browser():
                while True:
                    message = await ws.receive()
                    if message["type"] == "websocket.disconnect":
                        raise WebSocketDisconnect()
                    if message.get("bytes"):
                        SPENDING.need()
                        SPENDING.add(len(message["bytes"]) / 32_000 * PER_AUDIO_SECOND)  # 16,000 samples of 2 bytes a second
                        audio = base64.b64encode(message["bytes"]).decode()
                        await speech.send_realtime_audio_input(RealtimeAudioInput(audio=audio))
                    elif message.get("text"):  # the browser pressed stop
                        return await speech.send_realtime_end(RealtimeEnd())

            async def from_speech():
                number = 0
                async for event in speech:
                    if event.event == "transcript.partial":
                        await send(type="partial", text=event.text)
                    elif event.event == "transcript.final" and event.text.strip():
                        number += 1
                        await send(type="line", line=number, text=event.text)
                        job = asyncio.create_task(judge(number, event.text, earlier[-4:]))
                        jobs.add(job)
                        job.add_done_callback(jobs.discard)
                        earlier.append(event.text)
                    elif event.event == "error" and event.is_fatal:
                        raise RuntimeError(event.message)

            reader = asyncio.create_task(from_speech())
            writer = asyncio.create_task(from_browser())
            try:
                async with asyncio.timeout(MAX_SECONDS):
                    done, _ = await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    if writer in done:
                        await asyncio.wait({reader}, timeout=5)  # let the last words arrive
            finally:
                reader.cancel()
                writer.cancel()
        if jobs:
            await asyncio.wait(set(jobs), timeout=15)
        await send(type="done")
        await ws.close()
    except WebSocketDisconnect:
        pass
    except DayOver as error:
        await send(type="error", text=str(error))
        await ws.close()
    except TimeoutError:
        await send(type="error", text="Listening stops after 15 minutes. Start again to continue.")
        await ws.close()
    except Exception:
        log.exception("listening failed")
        try:
            await send(type="error", text="The connection to the speech service was lost. Start listening again.")
            await ws.close()
        except Exception:
            pass
    finally:
        live.discard(ws)
        for job in set(jobs):
            job.cancel()


app.mount("/sample", StaticFiles(directory=HERE / "sample"))
app.mount("/static", StaticFiles(directory=HERE / "static"))
