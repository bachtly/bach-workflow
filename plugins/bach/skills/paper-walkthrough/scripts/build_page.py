"""Embed paper JSON files into the walkthrough template.

Usage: python build_page.py <data_dir> <out.html> <count>
Reads <data_dir>/1.json .. <count>.json; missing files are listed on the page as "Not available".
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "template.html")

def main():
    data_dir, out, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
    papers, missing = [], []
    for n in range(1, count + 1):
        p = os.path.join(data_dir, f"{n}.json")
        if os.path.exists(p):
            papers.append(json.load(open(p, encoding="utf-8")))
        else:
            missing.append(n)
    # keep "</script>" inside strings from closing the script tag
    blob = json.dumps(papers, ensure_ascii=False).replace("</", "<\\/")
    html = open(TEMPLATE, encoding="utf-8").read()
    html = html.replace("__MISSING__", json.dumps(missing)).replace("__DATA__", blob)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w", encoding="utf-8").write(html)
    print(f"wrote {out}: {len(papers)} papers, missing {missing}")

if __name__ == "__main__":
    main()
