"""Compact CKS warnings while keeping each code and the available recovery text."""

from itertools import combinations


def bound_message(message: str, limit: int) -> str:
    return "…" + message[-(limit - 1):] if len(message) > limit else message


def make_room(warnings: list[dict], limit: int) -> list[dict]:
    """Make room for one new warning in a list already within the CKS bound."""
    if len(warnings) <= limit:
        return warnings

    groups: dict[tuple[str, str | None], list[int]] = {}
    for index, warning in enumerate(warnings):
        key = warning["code"], warning.get("safe_message")
        groups.setdefault(key, []).append(index)
    for (_, message), indexes in groups.items():
        if len(indexes) > 1:
            if message is not None:
                prefixed = f"{len(indexes)} notices. {message}"
                if len(prefixed) <= 512:
                    message = prefixed
            return _summarize(warnings, indexes, message)

    first_pair = None
    for left, right in combinations(range(len(warnings)), 2):
        if warnings[left]["code"] != warnings[right]["code"]:
            continue
        messages = [warnings[i]["safe_message"] for i in (left, right) if "safe_message" in warnings[i]]
        joined = " ".join(messages)
        if len(joined) <= 512:
            return _summarize(warnings, (left, right), joined)
        if first_pair is None:
            first_pair = (left, right), messages
    # A full CKS list necessarily repeats a code.
    assert first_pair is not None
    pair, messages = first_pair
    return _summarize(warnings, pair, " ".join(bound_message(message, 255) for message in messages))


def _summarize(warnings: list[dict], indexes: list[int] | tuple[int, int], message: str | None) -> list[dict]:
    first = indexes[0]
    summary = {"code": warnings[first]["code"], "ref": None}
    if message is not None:
        summary["safe_message"] = message
    removed = set(indexes)
    return [summary if i == first else warning for i, warning in enumerate(warnings)
            if i == first or i not in removed]
