"""Recognize a sentence that says exactly the same in the active and in the passive voice."""

from collections.abc import Sequence

from specdiff.compare.sentences import Amount, Sentence, Token

_IRREGULAR = {
    "bear": "borne",
    "begin": "begun",
    "break": "broken",
    "bring": "brought",
    "build": "built",
    "buy": "bought",
    "choose": "chosen",
    "cut": "cut",
    "do": "done",
    "draw": "drawn",
    "drive": "driven",
    "find": "found",
    "give": "given",
    "hold": "held",
    "keep": "kept",
    "lead": "led",
    "leave": "left",
    "lend": "lent",
    "make": "made",
    "meet": "met",
    "pay": "paid",
    "put": "put",
    "read": "read",
    "run": "run",
    "see": "seen",
    "sell": "sold",
    "send": "sent",
    "set": "set",
    "show": "shown",
    "spend": "spent",
    "take": "taken",
    "teach": "taught",
    "tell": "told",
    "undertake": "undertaken",
    "wear": "worn",
    "withdraw": "withdrawn",
    "write": "written",
}
PARTICIPLES = frozenset(_IRREGULAR.values())
# "Each guard shall open one door" and "One door shall be opened by each guard" can differ, and
# "its" can mean someone else after the order changed.
_ORDER_MATTERS = frozenset(
    "all any both each either every few many neither no none one only several some it its their "
    "his her our your own same such this that these those".split()
)

_MAX_PLACES = 200  # Limits the work for hostile texts.


def is_other_voice(first: Sentence, second: Sentence) -> bool:
    """Whether one is the passive of the other: "X shall keep Y" and "Y shall be kept by X"."""
    return _is_passive_of(first.tokens, second.tokens) or _is_passive_of(
        second.tokens, first.tokens
    )


def _is_passive_of(passive: Sequence[Token], active: Sequence[Token]) -> bool:
    modals = [[n for n, token in enumerate(tokens) if token.modal] for tokens in (passive, active)]
    if any(len(places) != 1 for places in modals):
        return False
    [[here], [there]] = modals
    thing, actor = _keys(passive[:here]), _keys(active[:there])
    if not thing or not actor or passive[here].key != active[there].key:
        return False
    for token in (*passive[:here], *active[:there]):
        if isinstance(token, Amount) or token.key[0] in _ORDER_MATTERS or token.key == (",",):
            return False
    done, does = _keys(passive[here + 1 :]), _keys(active[there + 1 :])
    if len(done) != len(does) + 1 + len(actor) - len(thing) or len(does) <= len(thing):
        return False
    if not _is_participle(str(done[0][0]), str(does[0][0])) or does[1 : 1 + len(thing)] != thing:
        return False
    # "By the actor" can stand before, between or after the other words.
    by_actor, rest, after = [("by",), *actor], does[1 + len(thing) :], done[1:]
    return any(
        after[n : n + len(by_actor)] == by_actor
        and after[:n] == rest[:n]
        and after[n + len(by_actor) :] == rest[n:]
        for n in range(min(len(after), _MAX_PLACES))
        if after[n] == ("by",)
    )


def _keys(tokens: Sequence[Token]) -> list[tuple[object, ...]]:
    return [token.key for token in tokens]


def _is_participle(word: str, verb: str) -> bool:
    if verb in _IRREGULAR:
        return word == _IRREGULAR[verb]
    if verb.endswith("e"):
        return word == f"{verb}d"
    if verb.endswith("y") and verb[-2:-1] not in "aeiou":
        return word == f"{verb[:-1]}ied"
    return word in (f"{verb}ed", f"{verb}{verb[-1:]}ed")
