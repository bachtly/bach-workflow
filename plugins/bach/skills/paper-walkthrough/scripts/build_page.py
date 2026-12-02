"""Embed paper JSON files into the walkthrough template and gather figure files.

Usage: python build_page.py <data_dir> <out.html> <count>
Reads <data_dir>/1.json .. <count>.json; missing files are listed on the page as "Not available".
Figure/table steps reference images by path relative to the site folder (the folder of out.html),
e.g. "figures/1/fig2.png". Files not already there are copied from <data_dir>/../site. The last line
printed is JSON: {"index": ..., "files": [{"as": "figures/1/fig2.png", "path": "<abs path>"}], "missing": [...]}
so the publish step can pass every file to publish_files.
"""
import json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "template.html")

def image_paths(paper):
    for st in paper.get("steps", []):
        for im in ([st["image"]] if st.get("image") else []) + list(st.get("images") or []):
            yield im

def main():
    data_dir, out, count = sys.argv[1], os.path.abspath(sys.argv[2]), int(sys.argv[3])
    site = os.path.dirname(out)
    papers, missing = [], []
    for n in range(1, count + 1):
        p = os.path.join(data_dir, f"{n}.json")
        if os.path.exists(p):
            papers.append(json.load(open(p, encoding="utf-8")))
        else:
            missing.append(n)
    files, lost = [], []
    for paper in papers:
        for im in dict.fromkeys(image_paths(paper)):
            dst = os.path.join(site, im)
            if not os.path.exists(dst):
                src = os.path.join(data_dir, "..", "site", im)
                if os.path.exists(src):
                    os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copyfile(src, dst)
                else:
                    lost.append(im); print("WARN missing image file:", im, file=sys.stderr); continue
            files.append({"as": im.replace("\\", "/"), "path": os.path.normpath(dst)})
    # keep "</script>" inside strings from closing the script tag
    blob = json.dumps(papers, ensure_ascii=False).replace("</", "<" + chr(92) + "/")
    html = open(TEMPLATE, encoding="utf-8").read()
    html = html.replace("__MISSING__", json.dumps(missing)).replace("__DATA__", blob)
    os.makedirs(site, exist_ok=True)
    open(out, "w", encoding="utf-8").write(html)
    print(f"wrote {out}: {len(papers)} papers, missing {missing}, {len(files)} image files, lost images {len(lost)}")
    print(json.dumps({"index": out, "files": files, "missing_images": lost}))

if __name__ == "__main__":
    main()
