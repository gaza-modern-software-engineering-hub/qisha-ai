"""In-memory disclosure for a scoped synthetic L2 aggregate model."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from qisha.modules.m15.ports import render_aggregate_metric


_MINIMUM_SUPPORT = 5
_ZERO_REASONS = {"E_ZERO", "K_ZERO", "V_ZERO", "NO_APPROVED_TARGET"}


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
    values = tuple(values)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("Expected nonempty identifiers")
    return values


def _read_cells(cells, locale):
    result = {}
    for key in _identifiers(cells.keys()):
        source = cells[key]
        fixed_slot = source.get("fixed_slot", False)
        existence_proven = source.get("existence_proven", False)
        if type(fixed_slot) is not bool or type(existence_proven) is not bool:
            raise ValueError("Structural slot proof must be boolean")
        if not (fixed_slot or existence_proven):
            continue

        people = frozenset(_identifiers(source["contributors"]))
        dependencies = frozenset(_identifiers(source.get("dependencies", ())))
        filter_id = source.get("filter_id")
        if filter_id is not None:
            _identifiers((filter_id,))
        denominator = source.get("denominator")
        payload = render_aggregate_metric(
            locale, value=source.get("value"), unit=source.get("unit"),
            denominator=denominator, reason_code=source.get("reason_code"),
        )
        if denominator is not None:
            dependencies |= {denominator}
        if payload.get("unit") == "count" and payload["exact"] != str(len(people)):
            raise ValueError("A count must match its distinct contributor set")
        result[key] = _Cell(people, filter_id, dependencies, payload)
    return result


def _additive_groups(groups, cells, held):
    """Accept only explicit count partitions with corroborating memberships."""
    valid = {}
    for parent, members in sorted(groups.items()):
        children = sorted(set(_identifiers(members)))
        keys = [parent, *children]
        if any(key not in cells or not cells[key].is_count for key in keys):
            held.update(keys)
            continue
        child_people = [cells[key].people for key in children]
        combined = frozenset().union(*child_people)
        if (not children or parent in children or combined != cells[parent].people
                or len(combined) != sum(map(len, child_people))):
            held.update(keys)
            continue
        valid[parent] = children
    return valid


def _apply_history(cells, history, floor, held):
    if history is None:
        held.update(cells)
        return
    for release in history:
        if release is None:
            held.update(cells)
            return
        try:
            old_floor = _threshold(release.get("threshold", _MINIMUM_SUPPORT))
            previous = _read_cells(release["cells"], "en")
            arabic = _read_cells(release["cells"], "ar")
            observable = release["projection"]
            if not isinstance(observable, Mapping) or previous.keys() != observable.keys():
                raise ValueError("Observable history does not match its proven slots")
            for key, prior in previous.items():
                payload = observable[key]
                if payload == {"state": "withheld"}:
                    continue
                if (payload not in (prior.payload, arabic[key].payload)
                        or len(prior.people) < old_floor):
                    raise ValueError("Inconsistent observable release")
        except (AttributeError, KeyError, TypeError, ValueError):
            held.update(cells)
            return

        for key, cell in cells.items():
            for old_key, prior in previous.items():
                same_slot = key == old_key and cell.filter_id == prior.filter_id
                same_count = (cell.is_count and prior.is_count and cell.people == prior.people)
                overlaps = not cell.people.isdisjoint(prior.people)
                if not (same_slot or overlaps):
                    continue
                if len(cell.people) < max(floor, old_floor):
                    held.add(key)
                if observable[old_key] == {"state": "withheld"}:
                    if same_slot or same_count:
                        held.add(key)
                elif not (same_slot and same_count):
                    # Without contribution-level evidence, the only overlapping
                    # replay this seam can certify is the identical count cell.
                    held.add(key)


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


def _apply_dependencies(cells, held):
    for key, cell in cells.items():
        if cell.dependencies - cells.keys() or cell.dependencies & held:
            held.add(key)
        reason = cell.payload.get("reason_code")
        if reason is not None and reason != "CALCULATION_FAILED" and not cell.dependencies:
            held.add(key)

    visible_metrics = [(key, cell) for key, cell in cells.items() if key not in held
                       and cell.payload.get("state") == "available" and not cell.is_count]
    for key, cell in visible_metrics:
        if any(not cell.people.isdisjoint(cells[other].people)
               for other in held if other in cells):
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


def _count_components(cells, held):
    pending = {key for key, cell in cells.items() if cell.is_count and key not in held}
    while pending:
        first = min(pending)
        pending.remove(first)
        component = {first}
        people = cells[first].people
        while linked := {key for key in pending if not people.isdisjoint(cells[key].people)}:
            component.update(linked)
            people = people.union(*(cells[key].people for key in linked))
            pending -= linked
        yield sorted(component), people


def _apply_count_proof(cells, held, floor):
    suppressed = [cell.people for key, cell in cells.items() if key in held and cell.is_count]
    for keys, people in _count_components(cells, held):
        populations = [cells[key].people for key in keys]
        basis = _basis(populations)
        patterns = {person: tuple(person in group for group in populations) for person in people}
        pattern_sizes = Counter(patterns.values())
        large_blocks = {person for person, pattern in patterns.items()
                        if pattern_sizes[pattern] >= floor}
        if len(basis) != len(_basis(group & large_blocks for group in populations)):
            # A linear combination can isolate contributions entirely within
            # small membership blocks. Withhold the connected count component.
            held.update(keys)
            continue
        for target in suppressed:
            overlap = target & people
            if overlap and not _reduce(dict.fromkeys(overlap, Fraction(1)), basis):
                # Protect recoverable fragments as well as complete hidden counts.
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
    groups = _additive_groups(additive_groups or {}, cells, held)
    _apply_history(cells, prior_releases, floor, held)
    _apply_overlapping_filters(cells, held)
    previous_size = -1
    while previous_size != len(held):
        previous_size = len(held)
        _apply_complements(cells, groups, small, held, floor)
        _apply_dependencies(cells, held)
        _apply_count_proof(cells, held, floor)

    return {key: {"state": "withheld"} if key in held else cell.payload
            for key, cell in cells.items()}
