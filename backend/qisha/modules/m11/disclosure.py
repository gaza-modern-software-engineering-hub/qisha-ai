"""In-memory disclosure for a scoped synthetic L2 aggregate model."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter
from unicodedata import normalize

from qisha.modules.m15.ports import render_aggregate_metric


_MINIMUM_SUPPORT = 5
_ZERO_REASONS = {"E_ZERO", "K_ZERO", "V_ZERO", "NO_APPROVED_TARGET"}
_CATALOGUE_RATIOS = {
    "pair_coverage_pct": ("K", "E"),
    "evidence_coverage_pct": ("V", "E"),
    "attainment_pct": ("A", "V"),
}
_CATALOGUE_MEANS = {"improvement_pp", "improvement_raw", "mean_post_pct", "mean_gap_pp"}


@dataclass(frozen=True)
class _Cell:
    people: frozenset[str]
    filter_id: str | None
    dependencies: frozenset[str]
    payload: dict

    @property
    def is_count(self):
        return self.payload.get("unit") == "count"


def _threshold(value):
    if type(value) is not int or value < _MINIMUM_SUPPORT:
        raise ValueError("An aggregate threshold must be an integer of at least five")
    return value


def _identifiers(values):
    if isinstance(values, (str, bytes, Mapping)):
        raise ValueError("Expected a collection of identifiers")
    try:
        values = tuple(values)
    except TypeError:
        raise ValueError("Expected a collection of identifiers") from None
    if any(not isinstance(value, str) or not value or value != value.strip()
           or not value.isprintable() or normalize("NFC", value) != value for value in values):
        raise ValueError("Expected canonical nonempty identifiers")
    return values


def _read_cells(cells, locale):
    if not isinstance(cells, Mapping):
        raise ValueError("Expected aggregate cells")
    result = {}
    for key in _identifiers(cells.keys()):
        source = cells[key]
        if not isinstance(source, Mapping):
            raise ValueError("Expected aggregate cell evidence")
        fixed_slot = source.get("fixed_slot", False)
        existence_proven = source.get("existence_proven", False)
        if type(fixed_slot) is not bool or type(existence_proven) is not bool:
            raise ValueError("Structural slot proof must be boolean")
        if not (fixed_slot or existence_proven):
            continue

        people = frozenset(_identifiers(source.get("contributors")))
        dependencies = frozenset(_identifiers(source.get("dependencies", ())))
        filter_id = source.get("filter_id")
        if filter_id is not None:
            _identifiers((filter_id,))
        denominator = source.get("denominator")
        try:
            payload = render_aggregate_metric(
                locale, value=source.get("value"), unit=source.get("unit"),
                denominator=denominator, reason_code=source.get("reason_code"),
            )
        except (TypeError, ValueError):
            raise ValueError("Invalid aggregate metric evidence") from None
        if denominator is not None:
            dependencies |= {denominator}
        if payload.get("unit") == "count" and payload["exact"] != str(len(people)):
            raise ValueError("A count must match its distinct contributor set")
        result[key] = _Cell(people, filter_id, dependencies, payload)
    return result


def _additive_groups(groups, cells, held):
    """Accept only explicit count partitions with corroborating memberships."""
    valid = {}
    if not isinstance(groups, Mapping):
        raise ValueError("Expected partition evidence")
    for parent in sorted(_identifiers(groups.keys())):
        children = sorted(_identifiers(groups[parent]))
        keys = [parent, *children]
        if any(key not in cells or not cells[key].is_count for key in keys):
            held.update(keys)
            continue
        child_people = [cells[key].people for key in children]
        combined = frozenset().union(*child_people)
        if (not children or len(set(children)) != len(children)
                or parent in children or combined != cells[parent].people
                or len(combined) != sum(map(len, child_people))):
            held.update(keys)
            continue
        valid[parent] = children
    return valid


def _apply_history(cells, history, floor, held):
    if not isinstance(history, (tuple, list)):
        held.update(cells)
        return (), ()
    observed_counts = []
    suppressed_counts = []
    for release in history:
        try:
            if not isinstance(release, Mapping):
                raise ValueError("Expected observable release evidence")
            threshold_known = "threshold" in release
            old_floor = _threshold(release.get("threshold", _MINIMUM_SUPPORT))
            previous = _read_cells(release["cells"], "en")
            arabic = _read_cells(release["cells"], "ar")
            observable = release["projection"]
            if not isinstance(observable, Mapping) or previous.keys() != observable.keys():
                raise ValueError("Observable history does not match its proven slots")
            for key, prior in previous.items():
                payload = observable[key]
                if payload == {"state": "withheld"}:
                    if prior.is_count:
                        suppressed_counts.append(prior.people)
                    continue
                if (payload not in (prior.payload, arabic[key].payload)
                        or len(prior.people) < old_floor):
                    raise ValueError("Inconsistent observable release")
                if prior.is_count:
                    observed_counts.append((prior.people, old_floor if threshold_known else None))
        except (AttributeError, KeyError, TypeError, ValueError):
            held.update(cells)
            return (), ()

        for key, cell in cells.items():
            for old_key, prior in previous.items():
                same_slot = key == old_key and cell.filter_id == prior.filter_id
                same_count = (cell.is_count and prior.is_count and cell.people == prior.people)
                overlaps = not cell.people.isdisjoint(prior.people)
                if not (same_slot or overlaps):
                    continue
                if not threshold_known or len(cell.people) < max(floor, old_floor):
                    held.add(key)
                if observable[old_key] == {"state": "withheld"}:
                    if same_slot or same_count or not (cell.is_count and prior.is_count):
                        held.add(key)
                elif not (same_slot and same_count):
                    # Without contribution-level evidence, the only overlapping
                    # replay this seam can certify is the identical count cell.
                    held.add(key)
    return observed_counts, suppressed_counts


def _apply_overlapping_filters(cells, held):
    ordered = sorted(cells)
    for index, key in enumerate(ordered):
        left = cells[key]
        for other in ordered[index + 1:]:
            right = cells[other]
            if left.filter_id == right.filter_id or left.people.isdisjoint(right.people):
                continue
            if not (left.is_count and right.is_count and left.people == right.people):
                held.update((key, other))


def _apply_complements(cells, groups, small, held, floor):
    for parent, children in groups.items():
        if parent in small:
            held.update(children)
        if parent in held:
            continue

        hidden = [key for key in children if key in held]
        if not hidden:
            continue
        support = sum(len(cells[key].people) for key in hidden)
        visible = sorted(
            (len(cells[key].people), key) for key in children if key not in held
        )
        hidden_count = len(hidden)
        for size, key in visible:
            if hidden_count >= 2 and support >= floor:
                break
            held.add(key)
            support += size
            hidden_count += 1
        if hidden_count < 2 or support < floor:
            held.add(parent)


def _check_dependencies(cells, held):
    graph = TopologicalSorter({key: cell.dependencies for key, cell in cells.items()})
    try:
        graph.prepare()
    except CycleError:
        pass  # get_ready still enumerates everything independent of cycles.
    acyclic = set()
    while ready := graph.get_ready():
        acyclic.update(ready)
        graph.done(*ready)
    held.update(cells.keys() - acyclic)

    redundant_ratios = set()
    for key, cell in cells.items():
        difference = key == "missing_or_insufficient" and cell.is_count
        if any(dependency not in cells or not cells[dependency].people
               or (not difference and not cells[dependency].people <= cell.people)
               or cells[dependency].filter_id != cell.filter_id for dependency in cell.dependencies):
            held.add(key)
        reason = cell.payload.get("reason_code")
        if reason is not None and reason != "CALCULATION_FAILED":
            held.add(key)
        if difference:
            eligible, valid = cells.get("E"), cells.get("V")
            if (cell.dependencies != {"E", "V"} or eligible is None or valid is None
                    or not eligible.is_count or not valid.is_count or not valid.people <= eligible.people
                    or eligible.people - valid.people != cell.people):
                held.add(key)
        elif key == "missing_or_insufficient":
            held.add(key)
        denominator = cell.payload.get("denominator")
        if cell.payload.get("state") == "available" and key in _CATALOGUE_MEANS:
            held.add(key)
        if key in _CATALOGUE_RATIOS and cell.payload.get("state") == "available":
            expected_numerator, expected_denominator = _CATALOGUE_RATIOS[key]
            if (denominator != expected_denominator or cell.dependencies != {denominator, expected_numerator}
                    or cell.payload["unit"] != "pct"):
                held.add(key)
        if denominator is None:
            continue
        base = cells.get(denominator)
        numerators = cell.dependencies - {denominator}
        unit = cell.payload["unit"]
        if (key in held or base is None or not base.is_count or base.people != cell.people
                or len(numerators) != 1 or unit not in ("pct", "ratio")):
            held.add(key)
            continue
        numerator = cells[next(iter(numerators))]
        factor = 100 if unit == "pct" else 1
        if (not numerator.is_count or Fraction(cell.payload["exact"])
                != Fraction(factor * len(numerator.people), len(base.people))):
            held.add(key)
            continue
        redundant_ratios.add(key)
    return redundant_ratios


def _apply_dependencies(cells, held, redundant_ratios):
    for key, cell in cells.items():
        if cell.dependencies & held:
            held.add(key)
    visible_metrics = [(key, cell) for key, cell in cells.items() if key not in held
                       and not cell.is_count and key not in redundant_ratios]
    visible_counts = {name for name, item in cells.items() if item.is_count}
    for key, cell in visible_metrics:
        if any(not cell.people.isdisjoint(cells[other].people)
               for other in held | visible_counts
               if other in cells):
            held.add(key)

    # Arbitrary overlapping statistics can encode equations beyond count
    # partitions. Without a formula proof, only disjoint ones can coexist.
    for index, (key, cell) in enumerate(visible_metrics):
        for other, metric in visible_metrics[index + 1:]:
            if not cell.people.isdisjoint(metric.people):
                held.update((key, other))


def _reduce(row, basis):
    for pivot, equation in basis.items():
        factor = row.get(pivot)
        if factor is None:
            continue
        for person, coefficient in equation.items():
            value = row.get(person, 0) - factor * coefficient
            if value:
                row[person] = value
            else:
                row.pop(person, None)
    return row


def _basis(populations):
    basis = {}
    for people in populations:
        equation = _reduce(dict.fromkeys(people, Fraction(1)), basis)
        if equation:
            pivot = min(equation)
            coefficient = equation[pivot]
            basis[pivot] = {person: value / coefficient for person, value in equation.items()}
    return basis


def _count_components(populations):
    pending = set(range(len(populations)))
    while pending:
        first = min(pending)
        pending.remove(first)
        component = {first}
        people = populations[first]
        while linked := {key for key in pending if not people.isdisjoint(populations[key])}:
            component.update(linked)
            people = people.union(*(populations[key] for key in linked))
            pending -= linked
        yield sorted(component), people


def _apply_count_proof(cells, held, floor, history, historical_targets):
    suppressed = [cell.people for key, cell in cells.items() if key in held and cell.is_count]
    suppressed.extend(historical_targets)
    current = sorted(key for key, cell in cells.items() if cell.is_count and key not in held)
    populations = [cells[key].people for key in current] + [group for group, _ in history]
    current_size = len(current)
    for indexes, people in _count_components(populations):
        keys = [current[index] for index in indexes if index < current_size]
        if not keys:
            continue
        historical_floors = [history[index - current_size][1] for index in indexes if index >= current_size]
        if None in historical_floors:
            held.update(keys)
            continue
        threshold = max([floor, *historical_floors])
        groups = list(dict.fromkeys(populations[index] for index in indexes))
        basis = _basis(groups)
        patterns = {person: tuple(person in group for group in groups) for person in people}
        pattern_sizes = Counter(patterns.values())
        large_blocks = {person for person, pattern in patterns.items()
                        if pattern_sizes[pattern] >= threshold}
        if len(basis) != len(_basis(group & large_blocks for group in groups)):
            # A linear combination can isolate contributions entirely within
            # small membership blocks. Withhold the connected count component.
            held.update(keys)
            continue
        for target in suppressed:
            overlap = target & people
            if overlap and len(basis) != len(_basis(group - overlap for group in groups)):
                # Any equation supported inside the target recovers part of it.
                held.update(keys)
                break


def project(raw_cells, additive_groups, prior_releases, threshold, locale):
    floor = _threshold(threshold)
    if locale not in ("ar", "en"):
        raise ValueError("Unsupported measurement locale")
    cells = _read_cells(raw_cells, locale)
    small = {key for key, cell in cells.items() if len(cell.people) < floor}
    held = small | {key for key, cell in cells.items()
                    if cell.payload.get("reason_code") in _ZERO_REASONS}
    groups = _additive_groups({} if additive_groups is None else additive_groups, cells, held)
    history, historical_targets = _apply_history(cells, prior_releases, floor, held)
    redundant_ratios = _check_dependencies(cells, held)
    _apply_overlapping_filters(cells, held)
    previous_size = -1
    while previous_size != len(held):
        previous_size = len(held)
        _apply_complements(cells, groups, small, held, floor)
        _apply_dependencies(cells, held, redundant_ratios)
        _apply_count_proof(cells, held, floor, history, historical_targets)

    return {key: {"state": "withheld"} if key in held else cell.payload
            for key, cell in cells.items()}
