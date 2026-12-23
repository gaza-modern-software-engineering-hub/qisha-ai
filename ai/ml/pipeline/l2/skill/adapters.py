"""v1.20: readers for the two open skill datasets (D08 workbook, SBL-AR csv). Standard library only. They return plain dictionaries; nothing is written anywhere.

D08 (Zenodo 24447994, CC BY 4.0): pretest/posttest Technical Competence (TC) and Troubleshooting Skills (TS), final scores are the mean of two assessors, intact classes.
SBL-AR (Mendeley 296zf2tgdp, CC BY 4.0): pre/post cognitive-skill scores, total out of 30 with documented subscale maxima in the column names."""
import csv
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_xlsx(path):
    """{sheet name: [row dict by column letter]}. Strings are kept as strings, numbers as text; the caller converts what it needs."""
    z = zipfile.ZipFile(path)
    shared = ["".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
    names = [s.get("name") for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", NS)]
    out = {}
    for i, name in enumerate(names, 1):
        rows = []
        for r in ET.fromstring(z.read("xl/worksheets/sheet%d.xml" % i)).iter("{%s}row" % NS["m"]):
            row = {}
            for c in r.findall("m:c", NS):
                v = c.find("m:v", NS)
                if v is None:
                    continue
                col = re.match(r"[A-Z]+", c.get("r")).group()
                row[col] = shared[int(v.text)] if c.get("t") == "s" else v.text
            rows.append(row)
        out[name] = rows
    return out


def read_d08(path):
    sheets = read_xlsx(path)
    wide = sheets["Main_Data_Wide"]
    head = {v: k for k, v in wide[0].items()}
    people = []
    for r in wide[1:]:
        people.append({"id": r[head["Participant_ID"]], "group": r[head["Group"]], "tc_pre": float(r[head["TC_PRE"]]), "tc_post": float(r[head["TC_POST"]]),
                       "ts_pre": float(r[head["TS_PRE"]]), "ts_post": float(r[head["TS_POST"]]), "stored_tc_gain": float(r[head["TC_GAIN"]]), "stored_ts_gain": float(r[head["TS_GAIN"]])})
    long_rows = sheets["PrePost_Long"]
    lh = {v: k for k, v in long_rows[0].items()}
    long_ids = {r[lh["Participant_ID"]] for r in long_rows[1:]}
    return {"people": people, "long_ids": long_ids, "readme": {r.get("A"): r.get("B") for r in sheets["README"]}}


def read_sblar(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        rec = {"id": r["participant_id"], "group": r["group"], "college": r["college"]}
        for k, v in r.items():
            if k not in ("participant_id", "group", "college") and not k.endswith("band"):
                rec[k] = float(v)
        rec["pre_band"], rec["post_band"] = r["pre_band"], r["post_band"]
        out.append(rec)
    return out
