"""The CSV form of one available aggregate report (API-RP-04, NFR-036).

Values are copied as the report shows them. A shape the report does not have is
refused, so nothing outside the approved projection can reach a file.
"""
import csv
import io
import re
import unicodedata

from qisha.modules.m15.ports import status_labels

LABEL = ("data_label", "SYNTHETIC L2")
COLUMNS = ("section", "field", "state", "value", "display", "unit", "label")
_FORMULA = tuple("=+-@\uff1d\uff0b\uff0d\uff20")
# A signed number is data, not a formula, and stays literal.
_NUMBER = re.compile(r"[+-]?[0-9]+(?:[./][0-9]+)?\Z")
_CELLS = {("state",): "withheld", ("n", "state"): "available",
          ("display", "exact", "state", "unit"): "available"}
_CONTEXT = {"run_ref", "result_status", "period", "version_set", "source_refs"}


def neutralize(text):
    """Keep a spreadsheet from running a text cell; invisible leading characters do not hide one."""
    if _NUMBER.match(text):
        return text
    start = 0
    while start < len(text) and unicodedata.category(text[start])[0] in "CZ":
        start += 1
    return "'" + text if text.startswith(("\t", "\r")) or text.startswith(_FORMULA, start) else text


def _exact(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError("report_shape")
    return value


def _cell(name, cell, labels):
    if type(cell) is not dict or _CELLS.get(tuple(sorted(cell)), "") != cell.get("state"):
        raise ValueError("report_shape")
    state = cell["state"]
    if state == "withheld":
        return "indicators", name, state, "", "", "", labels[state]
    if "n" in cell:
        return "indicators", name, state, str(cell["n"]), "", "", ""
    return ("indicators", name, state, cell["exact"], cell["display"], cell["unit"],
            labels[cell["unit"]])


def _rows(report, labels):
    _exact(report, ("state", "id", "report_type", "scope", "context", "generated_at", "rows"))
    if report["state"] != "available" or len(report["rows"]) != 1:
        raise ValueError("report_shape")
    context, scope = _exact(report["context"], _CONTEXT), _exact(
        report["scope"], ("program_id", "cohort_id", "group_id"))
    table = _exact(report["rows"][0], ("state", "section_ref", "context", "denominators", "metrics"))
    if (table["state"], table["section_ref"], table["context"]) != ("available", "indicators", context):
        raise ValueError("report_shape")
    facts = [("report", name, report[name]) for name in ("id", "report_type", "generated_at")]
    facts += [("scope", name, scope[name]) for name in ("program_id", "cohort_id", "group_id")]
    facts += [("context", name, context[name]) for name in ("run_ref", "result_status")]
    period = _exact(context["period"], ("starts_at", "ends_at"))
    facts += [("context", name, period[name]) for name in ("starts_at", "ends_at")]
    facts += [("context", *item) for item in context["version_set"].items()]
    for source in context["source_refs"]:
        facts.append(("context", _exact(source, ("kind", "ref"))["kind"], source["ref"]))
    for section, name, value in facts:
        yield section, name, "available", value, "", "", ""
    for name, cell in (*table["denominators"].items(), *table["metrics"].items()):
        yield _cell(name, cell, labels)


def render_csv(report, locale):
    """UTF-8 bytes of a report payload; ValueError when it is not an available report."""
    if type(report) is not dict:
        raise ValueError("report_shape")
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(LABEL)
    writer.writerow(COLUMNS)
    for row in _rows(report, status_labels(locale)):
        writer.writerow([neutralize(cell) for cell in row])
    return output.getvalue().encode("utf-8")
