"""Check every step's quote (and context_before+quote+context_after) appears verbatim in the raw paper text.

Usage: python verify_quotes.py <raw.txt> <paper.json> [--write]
--write sets each step's "verified" field and saves the JSON.
Figure/table steps ("kind": "figure"|"table") are checked by their caption instead: normalised, with the
"Figure k:" / "Table k." prefix ignored. A step without a caption is reported but never fails.
Exit code 1 if any quote or caption fails.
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
    bad, nocap, caps, capok = 0, [], 0, 0
    label_re = re.compile(r"^(figure|fig\.|table)\s+[a-z]?\.?\d+[a-z]?\s*[:.|]?\s*")
    for i, st in enumerate(data["steps"], 1):
        if st.get("kind", "text") in ("figure", "table"):
            cap = label_re.sub("", norm(st.get("caption", "")), count=1)
            if not cap:
                nocap.append(f"{i} ({st.get('label', '?')})"); st["verified"] = None; continue
            caps += 1
            ok = cap in raw or (len(cap) > 60 and cap[:60] in raw and cap[-30:] in raw)
            st["verified"] = ok; capok += ok
            if not ok:
                bad += 1
                print(f"FAIL step {i} caption of {st.get('label')}: {st['caption'][:80]}")
            continue
        q = norm(st["quote"])
        full = norm(" ".join(x for x in (st.get("context_before", ""), st["quote"], st.get("context_after", "")) if x))
        ok = bool(q) and q in raw and full in raw
        st["verified"] = ok
        if not ok:
            bad += 1
            print(f"FAIL step {i}: quote_found={q in raw} with_context={full in raw} :: {st['quote'][:80]}")
    nt = sum(1 for st in data["steps"] if st.get("kind", "text") == "text")
    print(f"text: {nt - sum(1 for st in data['steps'] if st.get('kind', 'text') == 'text' and st['verified'] is False)}/{nt} verified; captions: {capok}/{caps} verified; no caption: {nocap or 'none'}")
    if write:
        json.dump(data, open(json_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
