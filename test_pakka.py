"""Offline checks for the parts that must never be wrong: the maths and the clause splitting."""
from pakka import as_number, batches, cost_clause, in_document, indian, loan_cost, numbers, savings_cost, script, to_clauses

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
assert [len(x) for x in batches([a] * 450)] == [200, 200, 50]

whole = "5. Surrender and withdrawal\n\n5.1 No surrender value for two years.\n\n| Year | Share |\n|---|---|\n| 1 | 0% |\n\n5.3 Partial withdrawal is not available."
c = to_clauses([{"page_num": 2, "blocks": [{"text": whole, "layout_tag": "paragraph", "bbox_norm": [0.1, 0.1, 0.9, 0.5]}]}])
assert [x["label"] for x in c] == ["5.1", "", "5.3"] and c[0]["heading"].startswith("5. Surrender"), c
assert abs(c[-1]["box"][3] - 0.5) < 1e-9 and c[0]["box"][1] > 0.1
print("ok")
