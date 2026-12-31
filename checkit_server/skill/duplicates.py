"""Read-only whole-row and explicitly mapped duplicate screening."""
from collections import deque
from hashlib import sha256

if __package__:
    from .record_inputs import Inputs, LIMIT, integer, main, require
else:
    from record_inputs import Inputs, LIMIT, integer, main, require


def _fingerprint(fields):
    # NUL cannot occur in accepted CSV or XML fields. Preserve spelling and order.
    return sha256("\0".join(fields).encode("utf-8")).digest()


def _example(examples, kind, first, repeat):
    group = examples.setdefault(kind, [])
    if len(group) < LIMIT:
        group.append(dict(first=first, repeat=repeat))


def audit(mapping, root):
    inputs = Inputs(mapping, root)
    width = mapping.get("block_size", 3)
    require(integer(width, 2, 32) and ("block_size" not in mapping or inputs.mapped))
    seen_rows, keys, values, blocks = {}, {}, {}, {}
    conflicts, examples = set(), {}
    rows = excess = different_keys = repeated = flat = windows = 0
    for source, records in inputs.read():
        recent = deque(maxlen=width)
        for number, row in records:
            table = inputs.tables[-1]
            pos = (table["source"], table["sheet"], number)
            rows += 1
            first = seen_rows.setdefault(_fingerprint(row), pos)
            if first != pos:
                excess += 1
                _example(examples, "exact_excess", first, pos)
            if not inputs.mapped:
                continue
            key = _fingerprint(row[i-1] for i in source["key_columns"])
            value = _fingerprint(row[i-1] for i in source["value_columns"])
            first_value, first = keys.setdefault(key, (value, pos))
            if first_value != value and key not in conflicts:
                conflicts.add(key)
                _example(examples, "key_conflicts", first, pos)
            first_key, first = values.setdefault(value, (key, pos))
            if first_key != key:
                different_keys += 1
                _example(examples, "different_key_values", first, pos)

            # Never concatenate across sheets, empty lines or unparsed records.
            if recent and recent[-1][0][2] + 1 != number:
                recent.clear()
            recent.append((pos, key, value))
            if len(recent) < width:
                continue
            windows += 1
            key_run = sha256(b"".join(x[1] for x in recent)).digest()
            value_run = sha256(b"".join(x[2] for x in recent)).digest()
            start = recent[0][0]
            first_keys, first = blocks.setdefault(value_run, (key_run, start))
            if first_keys == key_run:
                continue
            if all(item[2] == value for item in recent):
                flat += 1
                _example(examples, "constant_blocks", first, start)
            else:
                repeated += 1
                _example(examples, "repeated_blocks", first, start)

    result = inputs.result()
    result.update(rows=rows, exact_excess=excess, examples=examples, mapped=inputs.mapped,
                  key_conflicts=len(conflicts) if inputs.mapped else None,
                  different_key_values=different_keys if inputs.mapped else None,
                  block_size=width if inputs.mapped else None, windows=windows,
                  repeated_blocks=repeated if inputs.mapped else None,
                  constant_blocks=flat if inputs.mapped else None)
    if result["status"] == "ok" and rows < 2:
        result.update(status="not_tested", reason="insufficient_rows")
    result["block_status"] = "ok" if result["status"] == "ok" and windows >= 2 else "not_tested"
    return result


if __name__ == "__main__":
    main(audit)
