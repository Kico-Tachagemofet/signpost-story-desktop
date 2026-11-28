"""Exact path cost spans and prefix accounting, shared by BP/BQ/K3.

Offsets are integer distance units along one immutable geometric segment. Rates
are exact nonnegative rational costs. Round only after summing the reached spans
of that segment; completed segments retain the established1u quantization.
"""
from fractions import Fraction

SPAN_KEYS = frozenset(("start_offset_u", "end_offset_u", "cost_numerator", "cost_denominator"))
CURSOR_KEYS = frozenset(("path_id", "path_fingerprint", "input_fingerprint", "geometry_fingerprint", "segment_index", "offset_u", "distance_travelled_u", "movement_spent_u", "processed_boundary_event_ids"))


class PathCostError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _need(condition, code, message):
    if not condition: raise PathCostError(code, message)


def rounded_cost(value):
    """Half away from zero; movement costs are nonnegative."""
    _need(isinstance(value, Fraction) and value >= 0, "PATH_COST_RATE", "Cost must be a nonnegative exact rational")
    return (2*value.numerator + value.denominator) // (2*value.denominator)


def validate_spans(segment):
    _need(type(segment) is dict and type(segment.get("distance_u")) is int and segment["distance_u"] >= 0,
          "PATH_COST_SPANS", "Segment distance must be a nonnegative strict integer")
    distance, spans = segment["distance_u"], segment.get("cost_spans")
    _need(type(spans) is list, "PATH_COST_SPANS", "Explicit cost_spans are required; no average-cost fallback")
    offset = 0
    for span in spans:
        _need(type(span) is dict and set(span) == SPAN_KEYS and all(type(v) is int for v in span.values()),
              "PATH_COST_SPANS", "A closed strict-integer span is required")
        _need(span["start_offset_u"] == offset and offset < span["end_offset_u"] <= distance,
              "PATH_COST_COVERAGE", "Spans cover the segment in order without gaps, overlap or zero length")
        _need(span["cost_numerator"] >= 0 and span["cost_denominator"] > 0, "PATH_COST_RATE", "Rate needs a nonnegative numerator and positive denominator")
        offset = span["end_offset_u"]
    _need(offset == distance and (bool(spans) == (distance > 0)), "PATH_COST_COVERAGE", "Nonzero segments require complete coverage; zero seams have no spans")


def segment_prefix_cost(segment, offset_u):
    validate_spans(segment)
    _need(type(offset_u) is int and 0 <= offset_u <= segment["distance_u"], "PATH_COST_OFFSET", "Prefix offset is outside this segment")
    exact = Fraction(0)
    for s in segment["cost_spans"]:
        length = max(0, min(offset_u, s["end_offset_u"]) - s["start_offset_u"])
        exact += Fraction(length*s["cost_numerator"], s["cost_denominator"])
    return rounded_cost(exact)


def path_cost_errors(path):
    if type(path) is not dict or type(path.get("segments")) is not list or type(path.get("movement_cost_u")) is not int or path["movement_cost_u"] < 0:
        return [("PATH_COST_SPANS", None)]
    errors = []
    for i, segment in enumerate(path["segments"]):
        try:
            validate_spans(segment)
            actual = segment_prefix_cost(segment, segment["distance_u"])
            if type(segment.get("movement_cost_u")) is not int or segment["movement_cost_u"] != actual:
                errors.append(("PATH_COST_TOTAL", i))
        except PathCostError as e: errors.append((e.code, i))
    if not errors and path["movement_cost_u"] != sum(s["movement_cost_u"] for s in path["segments"]):
        errors.append(("PATH_COST_TOTAL", None))
    return errors


def path_prefix_cost(path, segment_index, offset_u):
    errors = path_cost_errors(path)
    _need(not errors, errors[0][0] if errors else "PATH_COST_TOTAL", "Invalid original cost span/path total")
    segments = path["segments"]
    _need(type(segment_index) is int and 0 <= segment_index <= len(segments), "PATH_COST_OFFSET", "Prefix segment is outside this path")
    if segment_index == len(segments):
        _need(type(offset_u) is int and offset_u == 0, "PATH_COST_OFFSET", "Terminal index requires offset0")
        return sum(s["movement_cost_u"] for s in segments)
    return sum(s["movement_cost_u"] for s in segments[:segment_index]) + segment_prefix_cost(segments[segment_index], offset_u)


def cursor_cost(path, cursor):
    from .validator import fingerprint
    _need(path.get("path_fingerprint") == fingerprint({k: v for k, v in path.items() if k != "path_fingerprint"}),
          "PATH_FINGERPRINT", "Original path bytes, including its exact cost spans, changed")
    _need(type(cursor) is dict and set(cursor) == CURSOR_KEYS and all(type(cursor.get(k)) is int and cursor[k] >= 0 for k in
          ("segment_index", "offset_u", "distance_travelled_u", "movement_spent_u")), "PATH_CURSOR_POSITION", "Closed strict-integer cursor required")
    _need(all(cursor.get(k) == path[k] for k in ("path_id", "path_fingerprint", "input_fingerprint"))
          and cursor.get("geometry_fingerprint") == path["identity"]["geometry_fingerprint"], "PATH_CURSOR_BINDING", "Cursor must bind the original immutable path")
    index, offset = cursor.get("segment_index"), cursor.get("offset_u")
    cost = path_prefix_cost(path, index, offset)
    _need(cursor.get("distance_travelled_u") == sum(s["distance_u"] for s in path["segments"][:index]) + offset,
          "PATH_CURSOR_POSITION", "Cursor distance differs from its exact segment/offset")
    _need(type(cursor.get("movement_spent_u")) is int and cursor["movement_spent_u"] == cost, "PATH_CURSOR_COST", "Cursor spend differs from the exact reached spans")
    processed = cursor["processed_boundary_event_ids"]
    _need(type(processed) is list and all(type(x) is str for x in processed) and len(processed) == len(set(processed)), "PATH_BOUNDARY_PROGRESS", "Processed boundary IDs are a unique ordered list")
    reached = [b["event_id"] for i,s in enumerate(path["segments"]) for b in s["boundaries"] if i < index or i == index and b["offset_u"] <= offset]
    before = {b["event_id"] for i,s in enumerate(path["segments"]) for b in s["boundaries"] if i < index or i == index and b["offset_u"] < offset}
    _need(before <= set(processed) <= set(reached) and processed == [x for x in reached if x in processed], "PATH_BOUNDARY_PROGRESS", "Cursor cannot skip/reorder past boundaries or pre-process future ones")
    return cost
