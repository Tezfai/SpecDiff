"""Recognize sentences that say the same in another order: a moved adverb, or a reordered list.

What these rules accept is not shown as a change, so they are strict. Every word must be there
again, and each place where the order could matter is left to a person. Sentences that changed
places are left too, because they can be the steps of a procedure.
"""

from collections.abc import Iterator, Sequence

from specdiff.compare.restating import PARTICIPLES
from specdiff.compare.sentences import CONDITIONS, JOINERS, Amount, Sentence, Token

Key = tuple[object, ...]

# They belong to the verb wherever they stand.
_ADVERBIALS = tuple(
    tuple((word,) for word in phrase.split())
    for phrase in (
        "immediately",
        "promptly",
        "automatically",
        "without delay",
        "without undue delay",
        "in advance",
        "free of charge",
    )
)
_AFTER_A_VERB = frozenset("to of by at in with from for via through".split())
_IS = frozenset("is are was were been has have".split())
_POSSESSIVES = frozenset("its their his her our your my".split())
# "By size and weight" can mean by size first.
_BEFORE_A_LIST = frozenset(
    "in at of for to from with between on during including about against without via "
    "through".split()
)
# With these, the order of a list can matter.
_ORDER = frozenset(
    "respectively first second then next finally afterwards subsequently followed order rank "
    "priority precedence former latter".split()
)
_POINTING = _POSSESSIVES | frozenset(
    "it they them he she this that these those such same other".split()
)
_NOT_A_VERB = frozenset("always also either both neither only still not".split())


def is_rearranged(first: Sentence, second: Sentence) -> bool:
    """Whether both sentences are equal except for the place of an adverb or the order of a list."""
    old, new = first.tokens, second.tokens
    if len(old) != len(new):
        return False
    a, b = _keys(old), _keys(new)
    start = 0
    while start < len(a) and a[start] == b[start]:
        start += 1
    if start == len(a):
        return True
    end = len(a)
    while a[end - 1] == b[end - 1]:
        end -= 1
    return (
        _moved_adverbial(old, new, start, end)
        or _moved_adverbial(new, old, start, end)
        or _reordered_list(old, new, start, end)
    )


def _moved_adverbial(early: Sequence[Token], late: Sequence[Token], start: int, end: int) -> bool:
    """Whether the phrase at `start` of one sentence stands at the end of the part in the other."""
    for phrase in _ADVERBIALS:
        size = len(phrase)
        middle = end - start - size
        if middle < 1 or tuple(_keys(early[start : start + size])) != phrase:
            continue
        if _keys(late[start : end - size]) != _keys(early[start + size : end]):
            continue
        if tuple(_keys(late[end - size : end])) != phrase:
            continue
        if not (_is_free(early, start, size) and _is_free(late, end - size, size)):
            return False
        return _can_be_crossed(late[:start], late[start : end - size])
    return False


def _is_free(tokens: Sequence[Token], place: int, size: int) -> bool:
    """Whether the phrase here can only belong to the verb.

    It cannot if it may explain the next word: "report immediately dangerous faults", "immediately
    after the shift", "in advance of the meeting".
    """
    if place + size == len(tokens):
        return True
    if place > 0 and (tokens[place - 1].modal or tokens[place - 1].key[0] in _IS):
        return tokens[place + size].key[0] not in _AFTER_A_VERB | CONDITIONS
    if tokens[place + size].key == ("to",) and _is_infinitive(tokens, place + size):
        return False  # "Ask drivers immediately to log out."
    return tokens[place + size].key[0] in _AFTER_A_VERB and not (
        tokens[place].key == ("in",) and tokens[place + size].key == ("of",)
    )


def _is_infinitive(tokens: Sequence[Token], place: int) -> bool:
    """Whether a verb may follow this "to". "To the office" has a silent "the" instead."""
    if place + 1 == len(tokens):
        return True
    after = tokens[place + 1]
    return after.start - tokens[place].end < 2 and after.key[0] not in _POSSESSIVES


def _can_be_crossed(before: Sequence[Token], crossed: Sequence[Token]) -> bool:
    """Whether these words hold no second verb that the adverb could belong to."""
    if not _words(crossed).isdisjoint(JOINERS | CONDITIONS | {",", "not", "only"}):
        return False
    for n, token in enumerate(crossed):
        if token.modal:
            return False
        if token.key == ("to",) and _is_infinitive(crossed, n):
            return False
        word = str(token.key[0])
        if word.endswith(("ed", "ing")) or word in PARTICIPLES:
            is_main_verb = n == 0 and before and (before[-1].modal or before[-1].key[0] in _IS)
            if not is_main_verb:
                return False
    return True


def _reordered_list(old: Sequence[Token], new: Sequence[Token], start: int, end: int) -> bool:
    words = _words(old)
    if not words.isdisjoint(_ORDER) or sum(isinstance(x, Amount) for x in old) > 1:
        return False
    # The list is taken as long as it can be, so that words before or after it stay with their
    # part: "staff and visitors with a badge" is not "visitors and staff with a badge".
    while start > 0 and not _can_precede_a_list(old, start):
        start -= 1
    if any(x.key[0] in ("and", "or") for x in (*old[:start], *old[end:])):
        return False  # "Staff and visitors use the red and blue door" can go together one by one.
    while end < len(old) and not (old[end].modal or old[end].key[0] in _IS):
        end += 1
    if start == 0 and end == len(old):
        return False  # "Wash and dry." is an order of steps.
    items = [_items(tokens[start:end]) for tokens in (old, new)]
    if items[0] is None or items[1] is None:
        return False
    return sorted(items[0], key=repr) == sorted(items[1], key=repr)


def _can_precede_a_list(tokens: Sequence[Token], place: int) -> bool:
    last = tokens[place - 1]
    if last.key == ("to",):
        # "To the clerk and the driver" has a silent "the". "To stack and count" is an order.
        return tokens[place].start - last.end > 1
    if last.key[0] in _BEFORE_A_LIST:
        return True
    word = str(last.key[0])  # A verb: "shall accept" cards and cash.
    return (
        place > 1
        and tokens[place - 2].modal
        and not isinstance(last, Amount)
        and word.isalpha()
        and word not in _NOT_A_VERB
        and not word.endswith("ly")
    )


def _items(tokens: Sequence[Token]) -> list[list[Key]] | None:
    """The parts of "A, B and C", or None if it is not a simple list."""
    conjunctions = {x.key[0] for x in tokens if x.key[0] in ("and", "or")}
    words = _words(tokens) - {"and", "or"}
    if len(conjunctions) != 1 or any(x.modal or isinstance(x, Amount) for x in tokens):
        return None
    if not words.isdisjoint(JOINERS | CONDITIONS | _POINTING | {"not", "only", "no"}):
        return None
    items = list(_split(tokens))
    return items if len(items) > 1 and all(items) else None


def _split(tokens: Sequence[Token]) -> Iterator[list[Key]]:
    item: list[Key] = []
    for n, token in enumerate(tokens):
        if token.key[0] in (",", "and", "or"):
            # A comma before "and" is the same separator.
            if token.key == (",",) or tokens[n - 1].key != (",",):
                yield item
                item = []
        else:
            item.append(token.key)
    yield item


def _keys(tokens: Sequence[Token]) -> list[Key]:
    return [token.key for token in tokens]


def _words(tokens: Sequence[Token]) -> set[str]:
    return {str(token.key[0]) for token in tokens}
