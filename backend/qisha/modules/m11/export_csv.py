"""The CSV form of one available aggregate report (API-RP-04, W04-03 section 8.8).

One row per report section, in the fixed columns of the contract. References,
identifiers and metrics without a column never reach the file. That includes the
decision traces of a decision_loop report: API-RP-04 allows no opaque reference or
follow-up data in the file, and a trace holds nothing else.
"""
import csv
import io
import re
import unicodedata

LABEL = ("data_label", "SYNTHETIC L2")
_COUNTS = ("E", "K", "V", "A")
_METRICS = ("pair_coverage_pct", "improvement_pp", "evidence_coverage_pct", "attainment_pct")
_FORMULA = tuple("=+-@\uff1d\uff0b\uff0d\uff20")
# A signed number is data, not a formula, and stays literal.
_NUMBER = re.compile(r"[+-]?[0-9]+(?:[./][0-9]+)?\Z")
_SHOWN = {("n", "state"): "n", ("display", "exact", "state", "unit"): "display"}


def _neutralize(text):
    """Keep a spreadsheet from running a text cell; invisible leading characters do not hide one."""
    if _NUMBER.match(text):
        return text
    start = 0
    while start < len(text) and unicodedata.category(text[start])[0] in "CZ":
        start += 1
    return "'" + text if text.startswith(("\t", "\r")) or text.startswith(_FORMULA, start) else text


def _value(cell):
    """The number the report displays, or the state it shows instead of one."""
    if cell == {"state": "withheld"}:
        return "withheld"
    shown = _SHOWN.get(tuple(sorted(cell)))
    if shown is None or cell["state"] != "available":
        raise ValueError("report_shape")
    return str(cell[shown])


def _row(section):
    if section.get("state") != "available" or not set(_COUNTS) <= set(section["denominators"]):
        raise ValueError("report_shape")
    # The report gives a metric that does not apply no slot, so its column stays blank.
    metrics = section["metrics"]
    return [section["section_ref"], section["state"],
            *(_value(section["denominators"][name]) for name in _COUNTS),
            *(_value(metrics[name]) if name in metrics else "" for name in _METRICS)]


def render_csv(report):
    """UTF-8 bytes of a report payload; ValueError when it is not an available report."""
    if report["state"] != "available" or not report["rows"]:
        raise ValueError("report_shape")
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerows((LABEL, ("group", "state", *_COUNTS, *_METRICS)))
    for section in report["rows"]:
        writer.writerow([_neutralize(cell) for cell in _row(section)])
    return output.getvalue().encode("utf-8")
