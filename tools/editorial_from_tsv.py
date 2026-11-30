"""Convert the OJS editorial-board dump (../ojs_data/ijnc_editorial.tsv) into data/editorial.json.

After this, edit data/editorial.json by hand to update the board.
  python -I tools/editorial_from_tsv.py && python -I tools/build.py
"""
import csv, json, sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
TSV = WEB.parent / "ojs_data" / "ijnc_editorial.tsv"
sys.stdout.reconfigure(encoding="utf-8")


def clean(s):
    return "" if s in (None, "NULL") else " ".join(s.split())


def main():
    with open(TSV, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    groups, seen = [], set()
    for r in sorted(rows, key=lambda r: (float(r["gseq"] or 0), float(r["mseq"] or 0))):
        if not groups or groups[-1]["id"] != r["group_id"]:
            groups.append({"id": r["group_id"], "title": clean(r["grp"]), "members": []})
        name = " ".join(clean(r[k]) for k in ("first_name", "middle_name", "last_name") if clean(r[k]))
        if (r["group_id"], name) in seen:  # duplicate rows from multiple locales
            continue
        seen.add((r["group_id"], name))
        aff = clean(r["affiliation"])
        country = clean(r.get("country"))
        if country and country not in aff:
            aff = f"{aff}, {country}" if aff else country
        groups[-1]["members"].append({"name": name, "affiliation": aff})
    for g in groups:
        g.pop("id")
        print(f"{g['title']}: {len(g['members'])} members")
    (WEB / "data" / "editorial.json").write_text(json.dumps(groups, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
