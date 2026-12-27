# Pakka?

**Hear what they say. See what the paper says.**

Someone is selling your parents a policy: "12% guaranteed, withdraw anytime." The document says something else, on page 2, in English, in small print. Pakka listens to the pitch and checks each claim against the document while the salesperson is still talking.

**[Try it live](https://pakka-dis5.onrender.com)** (free hosting: the first visit can take a minute to wake up)

**[Watch it catch three claims in 30 seconds](https://cdn.jsdelivr.net/gh/aman99dex/pakka@dc9e31b/demo/pakka-live.mp4)** (a live run on the sample policy, with Bulbul voices)

No salesperson around? **Talk to a pushy agent** starts an AI agent that tries to sell you the made-up policy, in Hindi, while Pakka checks what it says.

1. Add the policy or loan paper, as a PDF or a photo.
2. Put the phone on the table and start listening.
3. Each claim is marked on the real page: matches, says otherwise, or not backed by the paper.
4. At the end, hear a short summary in your language, with the real yearly return or interest rate.

Built for the Sarvam Year-End Hackathon, "Save More Money" track.

## Run it

You need Python 3.11 or later and a [Sarvam API key](https://indus.sarvam.ai/key-management).

```
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # macOS and Linux: .venv/bin/pip
```

Create a file named `.env` containing `SARVAM_API_KEY=your key`, then:

```
.venv/Scripts/python -m uvicorn server:app --port 8020
```

Open http://localhost:8020 and choose "Play a sample pitch". The sample audio goes through the same live checking as a microphone.

## How it works

| Step | Sarvam product |
|---|---|
| Read the document, with the position of every clause | Document AI |
| Turn mixed Hindi and English speech into text, live | Saaras v4, realtime |
| Pull out each factual claim | Sarvam 105B Conversations |
| Find the deciding clause, then judge the claim, with a confidence | Sarvam Prism |
| Copy the premium, payout, EMI and fees | Sarvam 105B |
| Translate and speak the summary | Sarvam Translate, Bulbul v4 Flash |

Choices that keep it honest:

- **Code does the maths.** The model only copies numbers, and a number that is not printed in the document is rejected.
- **Code writes the summary** from checked claims. The model only translates it. If a number changes in translation, the English version is used.
- **It can say "not clear".** Below 60% confidence, or 70% before calling a claim true, Pakka asks you to read the clause yourself.
- **No figure beats a wrong figure.** Plans that also pay an income during the term get no yearly return, because the simple sum would be wrong.
- **Your papers stay in your browser.** Audio and documents go to Sarvam's API for processing. The server keeps no copy. Papers and past checks are saved in the browser you used, until you delete them there. Audio is never saved.

## Tests

- `python test_pakka.py` checks the maths, clause splitting and summary, offline.
- `python eval.py` runs 40 labelled claims in Hinglish, Hindi, Tamil, Bengali, Telugu and Marathi through the real API.

- `python eval_real.py folder lic hdfclife ergo sbi` runs 96 labelled claims about four real, public insurance documents of 18 to 53 pages. Add `fresh` for 28 more. The file says which PDFs to download.

| Latest result | Correct | False claim called true | True claim called false |
|---|---|---|---|
| Made-up policy, 40 claims | 40 | 0 | 0 |
| Four real documents, 124 claims | 115 | 1 | 0 |

Most of the other misses said "not clear" or "not backed by the paper". The author wrote all the claims, and results move by a few claims between runs. Loan papers have only been tried with a made-up one.

Four conversations at once on the 53-page policy, with voices talking over each other, got answers within 4 seconds.

## Limits

- Pakka cannot tell who is speaking, so a customer's own statement may also be checked.
- PDFs can have up to 100 pages. A PDF locked with a password has to be saved without it first.
- A public server stops for the day after about ₹60 of Sarvam credits. Set `DAILY_RUPEES` to change it. The count starts again when the server restarts.
- One server takes four conversations at a time, to stay inside Sarvam's pay-as-you-go limits.
- When one document describes several plan options, Pakka can mix up their rules.
- Pakka compares words with a document. It does not give financial advice.
- Tell the salesperson before you use it.

The sample company, policy and conversation are made up.
