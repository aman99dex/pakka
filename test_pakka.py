"""Offline checks for the parts that must never be wrong: the maths and the clause splitting."""
import asyncio
import io
import time

from pypdf import PdfReader, PdfWriter

from pakka import PAYS_ALONG_THE_WAY, DayOver, Pace, Spending, as_number, batches, cost_clause, in_document, indian, loan_cost, numbers, same_amounts, savings_cost, script, split_pdf, to_clauses

r = savings_cost(50_000, 10, 820_000, 20)
assert r["you_pay"] == 500_000 and abs(r["rate"] - 0.0323) < 0.001, r
assert abs(savings_cost(100, 1, 110, 1)["rate"] - 0.10) < 1e-6
assert savings_cost(100, 2, 150, 3)["rate"] < 0  # getting back less than you paid

assert "Rs 8,20,000" in cost_clause(r)["text"] and "first 10 years" in cost_clause(r)["text"]
assert [indian(n) for n in (950, 50_000, 820_000, 12_345_678)] == ["950", "50,000", "8,20,000", "1,23,45,678"]

r = loan_cost(100_000, 8_885, 12, 0)  # the standard EMI for 12% nominal
assert abs(r["rate"] - 0.1268) < 0.001, r
assert loan_cost(100_000, 8_885, 12, 3_000)["rate"] > r["rate"]  # fees make a loan dearer

assert in_document(820000, "Rs 8,20,000 at maturity") and not in_document(82000, "Rs 8,20,000")

assert (as_number("9,400"), as_number(12), as_number("about 5 to 6"), as_number(None)) == (9400, 12, None, None)
assert numbers("₹8,20,000 और ३.२%, 5.") == {820000, 3.2, 5}

cost = savings_cost(50_000, 10, 820_000, 20)
false = {"verdict": "contradicted", "claim": "No lock-in", "clause": {"text": "5.3 Partial withdrawal is not available."}}
assert script([false, false], cost).startswith("The agent said: No lock-in. But the paper says: Partial withdrawal")
assert "either" in script([false, false], None) and "3.2%" in script([false], cost)
assert script([{**false, "clause": cost_clause(cost)}], cost).count("3.2%") == 1
assert script([], None) == "The claims that could be checked matched the paper."

pages = [{"page_num": 1, "blocks": [
    {"reading_order": 2, "text": "5.3 Partial withdrawal is not available.", "layout_tag": "paragraph", "bbox_norm": [0, 0, 1, 1]},
    {"reading_order": 1, "text": "5. Surrender", "layout_tag": "section-title"},
    {"reading_order": 3, "text": "<table><tr><td>Year one</td><td>0%</td></tr><tr><td>2</td><td>30%</td></tr></table>", "layout_tag": "table"}]}]
a, b = to_clauses(pages)
assert (a["label"], a["heading"], a["page"]) == ("5.3", "5. Surrender", 1)
assert b["text"] == "Year one | 0%\n2 | 30%", b
assert [len(x) for x in batches([a] * 450)] == [250, 200]

def title(text, top=0.5):
    return {"text": text, "layout_tag": "section-title", "bbox_norm": [0, top, 1, top + 0.02]}
def line(text):
    return {"text": text, "layout_tag": "paragraph", "bbox_norm": [0, 0.5, 1, 0.6]}
nested = to_clauses([
    {"page_num": 1, "blocks": [title("Policy Wording", 0.05), title("SECTION C. EXCLUSIONS"), title("2. Standard Exclusions"),
                               title("c. Obesity:"), title("iv. Body Mass Index (BMI)"), line("A person above the limit of 40")]},
    {"page_num": 2, "blocks": [title("Policy Wording", 0.05), line("h. Excluded Providers and hospitals"), line("i. Treatment for Alcoholism"),
                               line("ii. Any other addictive condition")]},
    {"page_num": 3, "blocks": [title("Policy Wording", 0.05), title("3. Specific Exclusions"), line("War or any act of war")]}])
top = "SECTION C. EXCLUSIONS > 2. Standard Exclusions"
assert [c["heading"] for c in nested] == [top + " > c. Obesity: > iv. Body Mass Index (BMI)", top, top, top,
                                          "SECTION C. EXCLUSIONS > 3. Specific Exclusions"], nested

whole = "5. Surrender and withdrawal\n\n5.1 No surrender value for two years.\n\n| Year | Share |\n|---|---|\n| 1 | 0% |\n\n5.3 Partial withdrawal is not available."
c = to_clauses([{"page_num": 2, "blocks": [{"text": whole, "layout_tag": "paragraph", "bbox_norm": [0.1, 0.1, 0.9, 0.5]}]}])
assert [x["label"] for x in c] == ["5.1", "", "5.3"] and c[0]["heading"].startswith("5. Surrender"), c
assert abs(c[-1]["box"][3] - 0.5) < 1e-9 and c[0]["box"][1] > 0.1

paper = PdfWriter()
for n in range(45):
    paper.add_blank_page(100 + n, 100)
out = io.BytesIO()
paper.write(out)
parts = [PdfReader(io.BytesIO(part)).pages for part in split_pdf(out.getvalue())]
assert [len(p) for p in parts] == [20, 20, 5] and parts[2][0].mediabox.width == 140  # page 41 opens part 3


async def rush():
    pace, start = Pace(600), time.monotonic()  # 200 at once, then one every 0.1 s
    await asyncio.gather(*(pace.wait() for _ in range(205)))
    return time.monotonic() - start
assert 0.35 < asyncio.run(rush()) < 1.5
assert PAYS_ALONG_THE_WAY.search("Regular Guaranteed Income of Rs 93,460") and not PAYS_ALONG_THE_WAY.search("Maturity benefit")

day, real_time = Spending(limit=10), time.time
day.need(9)
day.add(9)
for rupees, message in ((2, "too long"), (0, None)):
    try:
        day.need(rupees)
        assert message is None
    except DayOver as error:
        assert message and message in str(error)
day.add(1)
try:
    day.need()
    raise AssertionError("the day's limit did not hold")
except DayOver as error:
    assert "limit for today" in str(error)
time.time = lambda: real_time() + 86400
day.need(9)  # a new day starts from zero
time.time = lambda: 18.5 * 3600 - 1
before = (day.left(), day.day)[1]
time.time = lambda: 18.5 * 3600  # 18:30 UTC is midnight in India
assert (day.left(), day.day)[1] == before + 1
time.time = real_time
# a zero the model dropped or added is put back, and nothing else is touched
line = "जी, 50,000 साल का मतलब है 10 साल में 50,00,000 जमा होंगे।"
assert same_amounts("5,00,000 will be deposited in 10 years.", line) == "50,00,000 will be deposited in 10 years."
assert same_amounts("50,000 a year is 50,00,000 in 10 years.", line) == "50,000 a year is 50,00,000 in 10 years."
assert same_amounts("500000 will be deposited.", line) == "50,00,000 will be deposited."
assert same_amounts("You get 5,00,000.", "50,000 हर साल, कुल 5 lakh") == "You get 5,00,000."
assert same_amounts("It gives 12% for 10 years.", line) == "It gives 12% for 10 years."
print("ok")
