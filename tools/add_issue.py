"""Add a new issue to data/articles.json from the usual editorial folder.

The folder (default: ../volVnumN/) must contain, as in previous issues:
  volVnumN.xlsx              header row "id, from, to, # pages, title, authors, ..., tag"
  pdf/upload/vVVnNNpXX.pdf   final PDFs (pdf/vVVnNNpXX.pdf is used if upload/ is missing)
  pdf/volVnumN.csv           optional: "vVVnNNpXX,Title" (preferred over xlsx titles)
The xlsx may have an extra header column "affiliations": one per author in author order,
separated by ";" (a single value is applied to all authors).

Usage:
  python -I tools/add_issue.py 17 1 --date 2027-01-05            # add Vol. 17 No. 1
  python -I tools/add_issue.py 17 1 --date 2027-01-05 --dry-run  # only show what would be added
  python -I tools/add_issue.py 17 1 --replace                    # overwrite an existing issue
Then:  python -I tools/build.py
"""
import argparse, csv, datetime, json, re, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract as X  # reuse PDF/xlsx helpers  # noqa: E402

import openpyxl  # noqa: E402


def cell_int(v):
    """xlsx page numbers are sometimes stored as dates (Excel serials)."""
    if isinstance(v, datetime.datetime):
        epoch = datetime.datetime(1899, 12, 30) if v >= datetime.datetime(1900, 3, 1) else datetime.datetime(1899, 12, 31)
        return (v - epoch).days
    return int(v) if v not in (None, "") else None


def read_xlsx(path):
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    hdr = next(i for i, r in enumerate(rows) if r and r[0] == "id")
    names = [str(c or "").strip().lower() for c in rows[hdr]]
    aff_col = names.index("affiliations") if "affiliations" in names else None
    out = []
    for r in rows[hdr + 1:]:
        if r[0] is None or not r[4] or not r[5]:
            continue
        affs = str(r[aff_col] or "") if aff_col is not None and aff_col < len(r) else ""
        out.append({"idx": cell_int(r[0]), "first": cell_int(r[1]), "last": cell_int(r[2]),
                    "title": X.norm(str(r[4])), "authors": X.norm(str(r[5])),
                    "affiliations": [X.norm(s) for s in affs.split(";")] if affs.strip() else [],
                    "tag": str(r[12] or "").strip() if len(r) > 12 else ""})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("volume", type=int)
    ap.add_argument("number", type=int)
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="publication date YYYY-MM-DD")
    ap.add_argument("--src", help="editorial folder (default ../volVnumN)")
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    v, n = a.volume, a.number
    src = Path(a.src) if a.src else X.SRC / f"vol{v}num{n}"
    data_file = X.DATA / "articles.json"
    data = json.loads(data_file.read_text(encoding="utf-8"))
    if any(i["volume"] == v and i["number"] == n for i in data["issues"]) and not a.replace:
        sys.exit(f"Vol. {v} No. {n} already exists; use --replace to overwrite.")

    rows = sorted(read_xlsx(src / f"vol{v}num{n}.xlsx"), key=lambda r: r["idx"])
    titles = {}
    csv_file = src / "pdf" / f"vol{v}num{n}.csv"
    if csv_file.exists():
        with open(csv_file, encoding="utf-8", errors="replace") as f:
            for r in csv.reader(f):
                if len(r) >= 2:
                    titles[r[0].strip()] = X.norm(r[1].replace("\\'", "'"))

    arts, special, warn = [], "", []
    for r in rows:
        aid = X.art_id(v, n, r["idx"])
        pdf = src / "pdf" / "upload" / f"{aid}.pdf"
        if not pdf.exists():
            pdf = src / "pdf" / f"{aid}.pdf"
        title = titles.get(aid) or r["title"]
        if titles.get(aid) and X.key(titles[aid]) != X.key(r["title"]):
            warn.append(f"{aid}: title from csv differs from xlsx -> using csv: {title}")
        rec = {"id": aid, "volume": v, "number": n, "seq": r["idx"],
               "title": title, "first_page": r["first"], "last_page": r["last"],
               "authors": [{"name": s, "affiliation": ""} for s in X.split_authors(r["authors"])],
               "abstract": "", "keywords": [], "section": "",
               "doi": X.doi(v, n, r["first"])}
        affs = r["affiliations"]
        if len(affs) == 1:          # one affiliation shared by all authors
            affs = affs * len(rec["authors"])
        if affs and len(affs) == len(rec["authors"]):
            for au, af in zip(rec["authors"], affs):
                au["affiliation"] = af
        elif affs:
            warn.append(f"{aid}: {len(affs)} affiliations for {len(rec['authors'])} authors (ignored)")
        elif not title.lower().startswith("preface"):
            warn.append(f"{aid}: no affiliations (add an 'affiliations' column to the xlsx, or edit articles.json)")
        is_preface = title.lower().startswith("preface")
        if is_preface:
            special = re.sub(r"^preface\s*:?\s*", "", title, flags=re.I)
            special = special[:1].upper() + special[1:]
        rec["section"] = "Regular Papers" if r["tag"] == "regular" else (special or "Regular Papers")
        if pdf.exists():
            rec["pdf"] = pdf.name
            if not is_preface:
                rec["abstract"], rec["keywords"] = X.pdf_front(pdf)
                if not rec["abstract"]:
                    warn.append(f"{aid}: abstract not found in PDF (edit data/articles.json by hand)")
            if not a.dry_run:
                X.OUT_PDF.mkdir(parents=True, exist_ok=True)
                shutil.copy(pdf, X.OUT_PDF / pdf.name)
        else:
            warn.append(f"{aid}: PDF not found ({pdf})")
        arts.append(rec)

    issue = {"volume": v, "number": n, "year": int(a.date[:4]), "date": a.date, "articles": arts}
    for r in arts:
        print(f"{r['id']}  {r['first_page']}-{r['last_page']}  {r['title'][:70]}")
        print(f"            {', '.join(x['name'] for x in r['authors'])} | {r['section'][:50]} | "
              f"abstract {len(r['abstract'])} chars, {len(r['keywords'])} keywords")
    for w in warn:
        print("WARNING", w)
    if a.dry_run:
        print("dry run: nothing written")
        return
    data["issues"] = [i for i in data["issues"] if not (i["volume"] == v and i["number"] == n)] + [issue]
    data["issues"].sort(key=lambda i: (i["volume"], i["number"]), reverse=True)
    data_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"added Vol. {v} No. {n} ({len(arts)} articles). Now run: python -I tools/build.py")


if __name__ == "__main__":
    main()
