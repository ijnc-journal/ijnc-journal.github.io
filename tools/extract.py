"""One-time extraction: build data/articles.json and docs/pdf/*.pdf from the
legacy OJS material in the parent ijnc/ directory.

Sources
  ojs_data/ijnc_articles.tsv, ijnc_issues.tsv  : OJS DB dump (article ids, seq, pages, titles)
  export/issueV-N.xml                          : OJS 2.4 native export (vol1-vol10no1, metadata + PDFs)
  volVnumN/volVnumN.xlsx, volVnumN/pdf/upload  : later issues (authors, PDFs)

Run:  python -I tools/extract.py
After this, data/articles.json is the source of truth; edit it by hand if needed.
"""
import base64, csv, html, io, json, os, re, sys, unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import fitz  # PyMuPDF
import openpyxl

WEB = Path(__file__).resolve().parent.parent
SRC = WEB.parent
OUT_PDF = WEB / "docs" / "pdf"
DATA = WEB / "data"
sys.stdout.reconfigure(encoding="utf-8")
csv.field_size_limit(10**8)


def read_tsv(name):
    with open(SRC / "ojs_data" / name, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


# --- text cleanup -----------------------------------------------------------
MOJIBAKE = re.compile(r"[Â-ô][\u0080-¿Œ-ƒˆ-˜–-™]+")


def fix_mojibake(s):
    def repl(m):
        try:
            # bytes undefined in cp1252 (0x81, 0x8d, 0x8f, 0x90, 0x9d) survive as C1 controls
            b = b"".join(bytes([ord(c)]) if 0x80 <= ord(c) < 0xa0 and c.encode("cp1252", "ignore") == b""
                         else c.encode("cp1252") for c in m.group(0))
            return b.decode("utf-8")
        except UnicodeError:
            return m.group(0)
    s = MOJIBAKE.sub(repl, s)
    # bytes 0x81/0x9d are undefined in cp1252 and were lost: "â€" was ”, "Ã" before l was Á
    return s.replace("â€", "”").replace("Ãl", "Ál")


def norm(s):
    s = unicodedata.normalize("NFKC", fix_mojibake(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def key(title):
    return re.sub(r"[^a-z0-9]", "", norm(title).lower())


ALLOWED = {"p", "br", "i", "em", "b", "strong", "sub", "sup", "ul", "ol", "li"}


def clean_html(s):
    """Keep a small whitelist of tags (no attributes) from OJS abstract HTML."""
    s = fix_mojibake(s or "")
    def tag(m):
        close, name = m.group(1), m.group(2).lower()
        if name not in ALLOWED:
            return " "
        return f"<{close}{name}>" if name != "br" else "<br>"
    s = re.sub(r"<(/?)([a-zA-Z0-9]+)[^>]*>", tag, s)
    s = s.replace("&nbsp;", " ")
    s = re.sub(r"<p>\s*</p>", "", s)
    s = re.sub(r"[ \t\r\n]+", " ", s).strip()
    if s and not s.startswith("<p>"):
        s = f"<p>{s}</p>"
    return s


def parse_pages(p):
    nums = re.findall(r"\d+", p or "")
    if not nums:
        return None, None
    return int(nums[0]), int(nums[-1])


# --- OJS DB dump ------------------------------------------------------------
issues, db, authors_db = {}, {}, {}


def name_case(s):
    """'KOHNO' -> 'Kohno' (DB sometimes stores surnames in capitals)."""
    return " ".join("-".join(p.capitalize() if p.isalpha() and p.isupper() and len(p) > 1 else p for p in w.split("-"))
                    for w in s.split())


def load_authors():
    raw = (SRC / "ojs_data" / "ijnc_authors.tsv").read_bytes().decode("utf-8")
    raw = raw.replace("\r\\n", "; ").replace("\r", "")  # multi-line affiliations: CR + literal backslash-n
    clean = lambda x: "" if x in (None, "NULL") else norm(x.replace("\\n", "; "))
    for r in csv.DictReader(io.StringIO(raw), delimiter="\t", quoting=csv.QUOTE_NONE):
        name = " ".join(clean(r[k]) for k in ("first_name", "middle_name", "last_name") if clean(r[k]))
        authors_db.setdefault(int(r["article_id"]), []).append(
            (int(r["seq"]), {"name": name_case(name), "affiliation": clean(r["affiliation"])}))
    for k in authors_db:
        authors_db[k] = [a for _, a in sorted(authors_db[k], key=lambda t: t[0])]


def load_db():
    """Load the OJS DB dump (only needed for the one-time migration)."""
    load_authors()
    for r in read_tsv("ijnc_issues.tsv"):
        v, n = int(r["volume"]), int(r["number"])
        issues[(v, n)] = {
            "volume": v, "number": n, "year": int(r["year"]),
            "date": r["date_published"][:10], "ojs_issue_id": int(r["issue_id"]),
            "articles": [],
        }
    for r in read_tsv("ijnc_articles.tsv"):
        db.setdefault((int(r["volume"]), int(r["number"])), []).append(r)
    for k, lst in db.items():
        # OJS "seq" is per section; order by first page instead (matches PDF numbering)
        lst.sort(key=lambda r: (parse_pages(r["pages"])[0] or 0, int(r["seq"])))
        # drop galley-less duplicates (same title+pages as a real entry), keep their ids as aliases
        keep = []
        for r in lst:
            dup = next((x for x in lst if x is not r and key(x["title"]) == key(r["title"])
                        and x["pages"] == r["pages"] and x["galley_id"] not in ("", "NULL")), None)
            if r["galley_id"] in ("", "NULL") and dup:
                dup.setdefault("aliases", []).append(int(r["article_id"]))
            else:
                keep.append(r)
        db[k] = keep

def art_id(v, n, i):
    return f"v{v:02d}n{n:02d}p{i:02d}"


def doi(v, n, first_page):
    """J-STAGE DOI: 10.15803/ijnc.<vol>.<no>_<first page> (verified on J-STAGE, Nov 2026)."""
    return f"10.15803/ijnc.{v}.{n}_{first_page}" if first_page else None


def base_record(v, n, i, r):
    first, last = parse_pages(r["pages"])
    return {
        "id": art_id(v, n, i), "volume": v, "number": n, "seq": i,
        "ojs_id": int(r["article_id"]),
        "ojs_galley_id": int(r["galley_id"]) if r["galley_id"] not in ("", "NULL") else None,
        "ojs_alias_ids": r.get("aliases", []),
        "title": norm(html.unescape(r["title"])), "first_page": first, "last_page": last,
        "authors": [dict(a) for a in authors_db.get(int(r["article_id"]), [])],
        "abstract": "", "keywords": [], "section": "",
        "doi": doi(v, n, first),
    }


# --- vol1 - vol10no1 : OJS native XML --------------------------------------
def from_xml(v, n):
    path = SRC / "export" / f"issue{v}-{n}.xml"
    root = ET.parse(path).getroot()
    xml_arts = []
    for sec in root.iter("section"):
        sec_title = norm(sec.findtext("title"))
        for a in sec.findall("article"):
            xml_arts.append((sec_title, a))
    by_title = {}
    for sec_title, a in xml_arts:
        by_title.setdefault(key(a.findtext("title")), []).append((sec_title, a))
    out = []
    for i, r in enumerate(db[(v, n)], 1):
        rec = base_record(v, n, i, r)
        cands = by_title.get(key(r["title"]), [])
        if not cands:
            print(f"  !! no XML match for {rec['id']} {rec['title'][:60]}")
            out.append(rec)
            continue
        sec_title, a = cands.pop(0)
        rec["section"] = sec_title
        rec["title"] = norm(a.findtext("title"))
        rec["abstract"] = clean_html(html.unescape(a.findtext("abstract") or ""))
        kw = norm(a.findtext("indexing/subject"))
        rec["keywords"] = [k.strip() for k in re.split(r"[;,]", kw) if k.strip()] if kw else []
        for au in (a.findall("author") if not rec["authors"] else []):
            name = " ".join(norm(au.findtext(t)) for t in ("firstname", "middlename", "lastname") if norm(au.findtext(t)))
            rec["authors"].append({"name": name, "affiliation": norm(au.findtext("affiliation"))})
        emb = a.find("galley/file/embed")
        if emb is not None and emb.text:
            pdf = OUT_PDF / f"{rec['id']}.pdf"
            pdf.write_bytes(base64.b64decode(emb.text))
            rec["pdf"] = pdf.name
        else:
            print(f"  !! no PDF in XML for {rec['id']}")
        out.append(rec)
    return out


# --- vol10no2 - : xlsx + PDFs -----------------------------------------------
def xlsx_authors(v, n):
    ws = openpyxl.load_workbook(SRC / f"vol{v}num{n}" / f"vol{v}num{n}.xlsx", read_only=True, data_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    hdr = next(i for i, r in enumerate(rows) if r and r[0] == "id")
    res = []
    for r in rows[hdr + 1:]:
        if r[0] is None or not r[5]:
            continue
        res.append({"title": norm(str(r[4] or "")), "authors": norm(str(r[5])), "tag": (r[12] or "").strip()})
    return res


def match_xlsx(meta, title):
    k = key(title)
    best = max(meta, key=lambda m: len(os.path.commonprefix([key(m["title"]), k])), default=None)
    if best and len(os.path.commonprefix([key(best["title"]), k])) >= 15:
        return best
    return None


def split_authors(s):
    s = re.sub(r",?\s+and\s+", ", ", s)
    return [a.strip() for a in s.split(",") if a.strip()]


def fold(s):
    s = unicodedata.normalize("NFKD", s)
    return re.sub(r"[^a-z]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def pdf_affiliations(path, names):
    """Map author name -> (name as printed in PDF, affiliation block under it on page 1)."""
    import difflib
    lines = [unicodedata.normalize("NFKC", l).strip() for l in fitz.open(path)[0].get_text().splitlines()]
    want = {fold(n): n for n in names}
    res, group, aff = {}, [], []
    started = False

    def match(line):
        f = fold(line)
        if not f or len(line) > 60:
            return None
        if f in want:
            return want[f]
        best = max(want, key=lambda w: difflib.SequenceMatcher(None, w, f).ratio())
        return want[best] if difflib.SequenceMatcher(None, best, f).ratio() >= 0.85 else None

    for l in lines:
        if l.startswith(("Received:", "Abstract", "Communicated")):
            break
        nm = match(l)
        if nm and nm not in res and nm not in [g for g, _ in group]:
            if aff:  # previous group finished
                for g, p in group:
                    res[g] = (p, ", ".join(aff))
                group, aff = [], []
            group.append((nm, l))
            started = True
        elif started and l and l.lower() != "and":
            aff.append(l)
    for g, p in group:
        res[g] = (p, ", ".join(aff))
    return res


def pdf_front(path):
    """Return (abstract_html, keywords) parsed from the first pages of an IJNC PDF."""
    doc = fitz.open(path)
    lines = []
    for i in range(min(3, doc.page_count)):
        pl = [unicodedata.normalize("NFKC", l).strip() for l in doc[i].get_text().splitlines()]
        while pl and not pl[-1]:
            pl.pop()
        if pl and re.fullmatch(r"\d+", pl[-1]):
            pl.pop()  # page number
        if i > 0 and pl:
            pl.pop(0)  # running header
        lines += pl + ["\f"]
    try:
        a0 = lines.index("Abstract")
    except ValueError:
        return "", []
    abs_lines, kw_lines, mode = [], [], "abs"
    footnote = re.compile(r"[\d*⋆†]\s?[A-Z][a-z]")
    skip = False
    for l in lines[a0 + 1:]:
        if l == "\f":
            if mode == "kw" and kw_lines:
                break
            skip = False
            continue
        if skip:
            continue
        if mode == "abs" and footnote.match(l):
            skip = True  # footnote block at page bottom; abstract may continue on next page
            continue
        if mode == "abs":
            if re.fullmatch(r"\d+", l) or re.fullmatch(r"(1\.?\s*)?Introduction", l):
                break  # page number / first section heading: no Keywords line
            if l.startswith("Keywords"):
                mode = "kw"
                l = l[len("Keywords"):].lstrip(": ")
                if l:
                    kw_lines.append(l)
                continue
            abs_lines.append(l)
        else:
            if not l or re.fullmatch(r"\d+", l) or l == "Introduction" or footnote.match(l) or "\x88" in l:
                break  # section number / heading / footnote
            kw_lines.append(l)
    # vocabulary of the whole paper, to decide how to join words hyphenated at line ends
    body = unicodedata.normalize("NFKC", " ".join(p.get_text() for p in doc)).lower()
    vocab = set(re.findall(r"[a-z]+", re.sub(r"[a-z]+-\s*\n\s*[a-z]+", " ", body)))  # skip line-end fragments

    def join(ls):
        s = ""
        for l in ls:
            if s.endswith("-") and l[:1].isalpha():
                head = re.search(r"([A-Za-z]+)-$", s)
                tail = re.match(r"[A-Za-z]+", l)
                h, t = (head.group(1).lower(), tail.group(0).lower()) if head and tail else ("", "")
                if not l[:1].islower() or not h or f"{h}-{t}" in body:
                    keep = True         # "High-" + "Performance", or compound used elsewhere
                elif h + t in vocab:
                    keep = False        # LaTeX hyphenation: "Exper-" + "iments"
                else:
                    keep = h in vocab and t in vocab  # "task-based" vs "substan-tial"
                s = s + l if keep else s[:-1] + l
            else:
                s = (s + " " + l) if s else l
        return s.strip()
    abstract = re.sub(r"\.\s?\d$", ".", join(abs_lines))  # trailing footnote mark
    abstract = re.sub(r"\b(trade-off)(?=[a-z])", r"\1 ", abstract)  # lost space after "ff" ligature
    kw =re.split(r"\s?(?:\d|\*|⋆|†)\s?(?=(?:This|Part|A|An|The)\s)", join(kw_lines))[0]  # drop footnote
    kws = []
    for k in re.split(r"[,;]", kw):
        k = k.strip().rstrip(".")
        if len(k) > 90:
            break  # ran into body/footnote text
        if k:
            kws.append(k)
    return (f"<p>{html.escape(abstract, quote=False)}</p>" if abstract else ""), kws


# Manual corrections (the published PDF is authoritative)
# Manual corrections (the published PDF is authoritative; author names/affiliations come from the OJS DB)
OVERRIDES = {
    "v14n02p07": {"title": "eSilo: A Secure Transaction Processing System with SGX"},
    "v16n01p04": {"names": {"Fernando H. Buzato": "Fernando H. L. Buzato"}},
    "v11n02p01": {"pages": (120, 120)},              # OJS DB said 119; PDF and J-STAGE say 120
    "v16n01p02": {"doi": "10.15803/ijnc.16.1_2_19"},  # irregular DOI registered on J-STAGE
}


def from_folder(v, n):
    meta = xlsx_authors(v, n)
    folder = SRC / f"vol{v}num{n}" / "pdf"
    out, special = [], ""
    for i, r in enumerate(db[(v, n)], 1):
        rec = base_record(v, n, i, r)
        m = match_xlsx(meta, rec["title"])
        ov = OVERRIDES.get(rec["id"], {})
        if "title" in ov:
            rec["title"] = ov["title"]
        if "pages" in ov:
            rec["first_page"], rec["last_page"] = ov["pages"]
            rec["doi"] = doi(v, n, rec["first_page"])
        if "doi" in ov:
            rec["doi"] = ov["doi"]
        for au in rec["authors"]:
            au["name"] = ov.get("names", {}).get(au["name"], au["name"])
        if rec["title"].lower().startswith("preface"):
            special = re.sub(r"^preface\s*:?\s*", "", rec["title"], flags=re.I)
            special = special[:1].upper() + special[1:]
        tag = (m or {}).get("tag", "")
        rec["section"] = "Regular Papers" if tag == "regular" else (special or "Regular Papers")
        src = folder / "upload" / f"{rec['id']}.pdf"
        if not src.exists():
            src = folder / f"{rec['id']}.pdf"
        if src.exists():
            ptitle = fitz.open(src).metadata.get("title") or ""
            if ptitle and len(os.path.commonprefix([key(ptitle), key(rec["title"])])) < 15 and not ov:
                print(f"  !! PDF/title mismatch {rec['id']}: pdf='{ptitle[:50]}' db='{rec['title'][:50]}'")
            (OUT_PDF / src.name).write_bytes(src.read_bytes())
            rec["pdf"] = src.name
            if not rec["title"].lower().startswith("preface"):
                rec["abstract"], rec["keywords"] = pdf_front(src)
                if not rec["abstract"]:
                    print(f"  ?? no abstract parsed for {rec['id']}")
        else:
            print(f"  !! missing PDF {src}")
        out.append(rec)
    return out


def main():
    load_db()
    OUT_PDF.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    for (v, n) in sorted(issues):
        print(f"vol{v} no{n}")
        xml = SRC / "export" / f"issue{v}-{n}.xml"
        issues[(v, n)]["articles"] = from_xml(v, n) if xml.exists() else from_folder(v, n)
    data = {"issues": [issues[k] for k in sorted(issues, reverse=True)]}
    (DATA / "articles.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(len(i["articles"]) for i in data["issues"])
    print(f"wrote {n} articles in {len(data['issues'])} issues")


if __name__ == "__main__":
    main()
