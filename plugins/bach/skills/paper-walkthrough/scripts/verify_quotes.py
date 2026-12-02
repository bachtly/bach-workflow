"""Check every step's quote (and context_before+quote+context_after) appears verbatim in the raw paper text.

Usage: python verify_quotes.py <raw.txt> <paper.json> [--write]
--write sets each step's "verified" field and saves the JSON.
Exit code 1 if any quote fails.
"""
import json, re, sys, unicodedata

def norm(s):
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace("­", "")
    s = re.sub(r"-\s*\n\s*", "", s)          # hyphenation across line breaks
    return re.sub(r"\s+", " ", s).strip().lower()

def main():
    raw_path, json_path = sys.argv[1], sys.argv[2]
    write = "--write" in sys.argv
    raw = norm(open(raw_path, encoding="utf-8").read())
    data = json.load(open(json_path, encoding="utf-8"))
    bad = 0
    for i, st in enumerate(data["steps"], 1):
        q = norm(st["quote"])
        full = norm(" ".join(x for x in (st.get("context_before", ""), st["quote"], st.get("context_after", "")) if x))
        ok = bool(q) and q in raw and full in raw
        st["verified"] = ok
        if not ok:
            bad += 1
            print(f"FAIL step {i}: quote_found={q in raw} with_context={full in raw} :: {st['quote'][:80]}")
    print(f"{len(data['steps']) - bad}/{len(data['steps'])} verified")
    if write:
        json.dump(data, open(json_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
