"""Words that exclude each other, and details that limit what a sentence allows.

"Before loading" and "after loading" cannot both be meant, so replacing one by the other is a
change. Two words that are only different prove nothing: "repaired" can be "fixed".
"""

from collections.abc import Sequence

from specdiff.compare.quantities import singular
from specdiff.compare.sentences import Amount, Token
from specdiff.compare.wording import content_words

# Within one group, no two words can mean the same. Words that could, such as "supervisor" and
# "manager", stand in different groups.
_GROUPS = tuple(
    frozenset(words.split())
    for words in (
        "before after",
        "first last",
        "first second third fourth fifth sixth seventh eighth ninth tenth",
        "inside outside",
        "internal external",
        "indoors outdoors",
        "open closed",
        "opened closed",
        "on off",
        "upper lower",
        "front back",
        "left right",
        "top bottom",
        "north south east west",
        "morning afternoon evening",
        "morning night",
        "day night",
        "weekday weekend",
        "monday tuesday wednesday thursday friday saturday sunday",
        "spring summer autumn winter",
        "january february april june july august september october november december",
        "minimum maximum",
        "increase decrease",
        "increased decreased",
        "allowed forbidden",
        "allowed prohibited",
        "permitted forbidden",
        "permitted prohibited",
        "accept reject",
        "accepted rejected",
        "approve reject",
        "approved rejected",
        "enable disable",
        "enabled disabled",
        "include exclude",
        "included excluded",
        "with without",
        "start end",
        "email post fax phone",
        "electronic paper",
        "oral written",
        "verbal written",
        "public private",
        "temporary permanent",
        "optional mandatory",
        "buyer seller",
        "landlord tenant",
        "employer employee",
        "lender borrower",
        "sender recipient",
        "employee visitor customer supplier",
        "employee contractor visitor customer",
        "director manager assistant clerk auditor accountant treasurer cashier driver technician "
        "engineer",
        "director supervisor assistant clerk auditor accountant treasurer cashier driver "
        "technician engineer",
    )
)
_PEOPLE = frozenset(
    "director manager supervisor assistant clerk auditor accountant treasurer cashier driver "
    "technician engineer officer head lead leader team department office board committee employee "
    "user owner supplier customer contractor administrator council".split()
)
_WRITTEN = content_words("written writing letter email signed signature")
_WRITTEN_THINGS = frozenset(
    "approval consent permission authorization authorisation confirmation request instruction "
    "notice".split()
)
_NOT_ONE_ACTOR = frozenset("and or , not by that which who ( )".split())
_MAX_ACTOR = 6


def exclude_each_other(old: Token, new: Token) -> bool:
    if any(isinstance(x, Amount) or x.modal for x in (old, new)):
        return False
    a, b = singular(str(old.key[0])), singular(str(new.key[0]))
    return a != b and any(a in group and b in group for group in _GROUPS)


def is_detail(added: Sequence[Token], after: Sequence[Token], known: frozenset[str]) -> bool:
    """Whether the added words say who must do something, or that it must be written.

    `after` is what follows them, and `known` are all content words of the other version.
    """
    words = [str(token.key[0]) for token in added]
    if words == ["in", "writing"]:
        return not _WRITTEN & known
    if words == ["written"]:
        following = singular(str(after[0].key[0])) if after else ""
        return following in _WRITTEN_THINGS and not _WRITTEN & known
    if words[0] != "by" or not 2 <= len(words) <= _MAX_ACTOR:
        return False
    if any(isinstance(x, Amount) or x.modal for x in added):
        return False
    actor = singular(words[-1])
    # What follows could belong to the actor: "by the manager of the other team".
    return (
        actor in _PEOPLE
        and not after
        and _NOT_ONE_ACTOR.isdisjoint(words[1:])
        and not any(word.endswith("ing") for word in words[1:])
        and not content_words(actor) & known
    )
