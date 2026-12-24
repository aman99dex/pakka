# Pakka?

**Hear what they say. See what the paper says.**

Someone is selling your parents a policy: "12% guaranteed, withdraw anytime." The document says something else, on page 2, in English, in small print. Pakka listens to the pitch and checks each claim against the document while the salesperson is still talking.

1. Add the policy or loan paper, as a PDF or a photo.
2. Put the phone on the table and start listening.
3. Each claim is marked on the real page: matches, says otherwise, or not in the paper.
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
- **It can say "not clear".** Below 60% confidence, Pakka asks you to read the clause yourself.
- **Pakka saves nothing.** Audio and documents go to Sarvam's API for processing. The server keeps no copy.

## Tests

- `python test_pakka.py` checks the maths, clause splitting and summary, offline.
- `python eval.py` runs 35 labelled claims in Hinglish, Hindi, Tamil, Bengali, Telugu and Marathi through the real API.

Latest result: 35 of 35 correct, median 0.4 seconds per claim. This is a small set, written by the author about one made-up two-page policy, so it shows the pipeline works. It does not predict accuracy on real policies.

## Limits

- Pakka cannot tell who is speaking, so a customer's own statement may also be checked.
- PDFs can have up to 20 pages.
- Pakka compares words with a document. It does not give financial advice.
- Tell the salesperson before you use it.

The sample company, policy and conversation are made up.
