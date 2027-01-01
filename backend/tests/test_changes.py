import random
import time

import pytest

from specdiff.compare.changes import Assessment, Difference, assess_change
from specdiff.compare.quotes import Quote
from specdiff.ingest.requirements import Requirement, parse_requirements

Shown = tuple[str, str | None, str | None, str | None]


def requirement(text: str) -> Requirement:
    return Requirement(None, None, (), text, " ".join(text.split()), 0, len(text), 1, 1)


def assess(old: str, new: str) -> Assessment:
    return assess_change(requirement(old), requirement(new))


def shown(item: Difference) -> Shown:
    old, new = (quote.text if quote else None for quote in (item.old, item.new))
    return item.kind, old, new, item.direction


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "Trains shall stop within 400 metres.",
            "Trains shall stop within 350 metres.",
            ("amount", "within 400 metres", "within 350 metres", "lower"),
        ),
        (
            "Deposits shall be at least 50 euros.",
            "Deposits shall be more than 50 euros.",
            ("amount", "at least 50 euros", "more than 50 euros", None),
        ),
        (
            "The call shall not take longer than 5 seconds.",
            "The call shall take at most 3 seconds.",
            ("amount", "not take longer than 5 seconds", "at most 3 seconds", "lower"),
        ),
        (
            "Lock the account after 5 failed attempts.",
            "Lock the account after 3 attempts.",
            ("amount", "5 failed", "3 attempts", "lower"),
        ),
        (
            "Load shall stay between 80 and 90 percent.",
            "Load shall stay between 85 and 90 percent.",
            ("amount", "between 80 and 90 percent", "between 85 and 90 percent", None),
        ),
        (
            "Return loans by 31 March 2027.",
            "Return loans by 30 April 2027.",
            ("amount", "31 March 2027", "30 April 2027", None),
        ),
        (
            "Logs shall be purged after a while.",
            "Logs shall be purged after 30 days.",
            ("amount", None, "30 days", None),
        ),
        (
            "Staff should wear badges.",
            "Staff shall wear badges.",
            ("strength", "should", "shall", "stronger"),
        ),
        (
            "Staff are required to wear badges.",
            "Staff may wear badges.",
            ("strength", "are required to", "may", "weaker"),
        ),
        (
            "Logs should not hold names.",
            "Logs shall not hold names.",
            ("strength", "should not", "shall not", "stronger"),
        ),
        ("Guests may smoke.", "Guests may not smoke.", ("negation", "may", "may not", None)),
        (
            "Guests shall smoke.",
            "Guests must never smoke.",
            ("negation", "shall", "must never", None),
        ),
        (
            "Gates shall stay closed.",
            "Gates shall stay closed unless a train is waiting.",
            ("exception", None, "unless a train is waiting", None),
        ),
        (
            "Except for medical bags, bags shall be checked.",
            "Bags shall be checked.",
            ("exception", "Except for medical bags", None, None),
        ),
        (
            "The alarm shall ring after closing time if motion is detected.",
            "The alarm shall ring if motion is detected.",
            ("condition", "after closing time", None, None),
        ),
        (
            "Guards shall check bags.",
            "During exhibitions, guards shall check bags.",
            ("condition", None, "During exhibitions", None),
        ),
        (
            "Tickets shall be checked.",
            "Tickets shall be checked. Inspectors shall photograph damage.",
            ("obligation", None, "Inspectors shall photograph damage", None),
        ),
        (
            "Goods are accepted between 07:00 and 15:00.",
            "Goods are accepted between 07:00 and 13:00.",
            ("amount", "15:00", "13:00", None),
        ),
        ("The desk opens at 8 am.", "The desk opens at 8 pm.", ("amount", "8 am", "8 pm", None)),
        ("Open 09:00-17:00.", "Open 09:00-16:30.", ("amount", "17:00", "16:30", None)),
        (
            "The desk closes at 15:00 CET.",
            "The desk closes at 14:00 CET.",
            ("amount", "15:00", "14:00", None),
        ),
        (
            "Rights are reviewed annually.",
            "Rights are reviewed every six months.",
            ("amount", "annually", "every six months", None),
        ),
        (
            "Reports are sent monthly.",
            "Reports are sent quarterly.",
            ("amount", "monthly", "quarterly", None),
        ),
        (
            "Audit it at least twice a year.",
            "Audit it at least 4 times a year.",
            ("amount", "at least twice a year", "at least 4 times a year", None),
        ),
        ("Take it twice daily.", "Take it daily.", ("amount", "twice daily", "daily", None)),
        (
            "Accept cards and cash.",
            "Accept cards, cash and vouchers.",
            ("item", None, "vouchers", None),
        ),
        (
            "Accept cards, vouchers or cash.",
            "Accept cards or cash.",
            ("item", "vouchers", None, None),
        ),
        ("Goats are weighed.", "Cows and goats are weighed.", ("item", None, "Cows", None)),
        (
            "A code is required for remote access.",
            "A code is required for remote access, email and all administrator accounts.",
            ("item", None, "email and all administrator accounts", None),
        ),
        (
            '"Defect" means any failure of a Product to meet its specification.',
            '"Defect" means any failure of a Product or its packaging to meet its specification.',
            ("item", None, "its packaging", None),
        ),
        (
            "Encrypt always and log every access.",
            "Encrypt always, log every access and delete after 90 days.",
            ("item", None, "delete after 90 days", None),
        ),
        (
            "Partial deliveries are accepted.",
            "Partial deliveries are accepted only with the prior agreement of the buyer.",
            ("condition", None, "only with the prior agreement of the buyer", None),
        ),
        (
            "Keys shall not be copied without written approval.",
            "Keys shall not be copied.",
            ("condition", "without written approval", None, None),
        ),
        (
            "The archive may be used by staff.",
            "The archive may only be used by staff.",
            ("condition", None, "only", None),
        ),
        (
            "Only the treasurer may open the safe.",
            "The treasurer may open the safe.",
            ("condition", "Only", None, None),
        ),
        (
            "Goods shall be scanned before loading.",
            "Goods shall be scanned after loading.",
            ("term", "before", "after", None),
        ),
        (
            "Discounts may be granted by sales directors.",
            "Discounts may be granted by sales managers.",
            ("term", "directors", "managers", None),
        ),
        (
            "Returns shall be inspected.",
            "Returns shall be inspected by the quality team.",
            ("detail", None, "by the quality team", None),
        ),
        (
            "Large orders shall be confirmed in writing.",
            "Large orders shall be confirmed.",
            ("detail", "in writing", None, None),
        ),
        (
            "Invoices shall be paid after approval.",
            "Invoices shall be paid after written approval.",
            ("detail", None, "written", None),
        ),
        (
            "The stock is counted twice a year.",
            "The stock is counted.",
            ("amount", "twice a year", None, None),
        ),
    ],
)
def test_one_proven_change(old: str, new: str, expected: Shown) -> None:
    result = assess(old, new)
    assert result.verdict == "material"
    assert [shown(item) for item in result.differences] == [expected]
    assert result.differences[0].material


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Exports shall finish within 1 hour.", "Exports shall finish within 60 minutes."),
        ("Lock it after 5 failed attempts.", "After 5 failed attempts, lock it."),
        ("The system shall lock an account.", "The System must lock the account."),
        ("Users must log in.", "Users are required to log in."),
        ("It shall not take more than 5 minutes.", "It shall take at most 300 seconds."),
        ("Codes shall not be shorter than 12 digits.", "Codes shall be 12 digits or more."),
        ("Keep data for 5-10 years.", "Keep data for between 5 and 10 years."),
        ("Return it by 5 March 2027.", "Return it by 2027-03-05."),
        ("Insure loans for $5,000.", "Insure loans for 5000 dollars."),
        ("Retry three times.", "Retry 3 times."),
        (
            "The user's multi-factor code shall work.",
            "The user\u2019s multi factor code shall work.",
        ),
        ("Open until 4 pm.", "Open until 16:00."),
        ("Open until 4 p.m. on Mondays.", "Open until 4 pm on Mondays."),
        ("Reports are sent monthly.", "Reports are sent every month."),
        ("Tanks are emptied every 14 days.", "Tanks are emptied every 2 weeks."),
        ("Review it at least once a year.", "Review it at least once every year."),
        ("The Safety Officer (SO) decides.", "The Safety Officer decides."),
        ("The Head of Security (HS) decides.", "The Head of Security decides."),
        ("The Supplier shall bear the costs.", "The costs shall be borne by the Supplier."),
        (
            "Finance shall pay invoices within 30 days.",
            "Invoices shall be paid by finance within 30 days.",
        ),
        ("Staff shall not copy keys.", "Keys shall not be copied by staff."),
        (
            "Drivers shall report damage to the shift leader without delay.",
            "Drivers shall report damage without delay to the shift leader.",
        ),
        (
            "Drivers shall immediately stop the conveyor.",
            "Drivers shall stop the conveyor immediately.",
        ),
        (
            "Accidents are immediately reported to the office.",
            "Accidents are reported to the office immediately.",
        ),
        (
            "Helmets and boots are worn in the hall.",
            "Boots and helmets are worn in the hall.",
        ),
        (
            "The report shall list revenue, costs and taxes.",
            "The report shall list costs, taxes and revenue.",
        ),
        (
            "Data shall be sent to the clerk and the driver.",
            "Data shall be sent to the driver and the clerk.",
        ),
        (
            "Delivery notes shall be retained for 2 years.",
            "Delivery notes shall be kept for 2 years.",
        ),
    ],
)
def test_rewording_with_the_same_meaning(old: str, new: str) -> None:
    for first, second in ((old, new), (new, old)):
        result = assess(first, second)
        assert (result.verdict, result.explained) == ("non_material", True)
        assert not any(item.material for item in result.differences)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # Equal in meaning, but not by any rule here. Claiming a change would be wrong.
        ("Files shall be at most 10 MB.", "Files shall be at most 10,000 KB."),
        ("Accept 300 requests per minute.", "Accept 5 requests per second."),
        ("Accept 300 requests per 60 seconds.", "Accept 5 requests per 1 second."),
        ("Lock after more than 4 attempts.", "Lock after at least 5 attempts."),
        ("Run the backup daily.", "Run the backup every 24 hours."),
        ("Keep it for half an hour.", "Keep it for 30 minutes."),
        ("Keep it for ninety days.", "Keep it for 90 days."),
        ("The service shall be up 24/7.", "The service shall be up 24 hours a day, 7 days a week."),
        ("The two servers shall share a key.", "The servers shall share a key."),
        ("Use 8 to 64 characters.", "Use at least 8 and at most 64 characters."),
        ("Take one of the 3 cards.", "Take 1 of the 3 cards."),
        ("As section 4 says, users shall log in.", "As section 5 says, users shall log in."),
        (
            "Access shall not be granted without approval.",
            "Access shall be granted only with approval.",
        ),
        ("Logging shall not be disabled.", "Logging shall be enabled."),
        ("Only staff may delete records.", "Nobody except staff may delete records."),
        ("Users may not delete logs.", "Users shall not delete logs."),
        ("End it after 60 minutes (1 hour).", "End it after 60 minutes."),
        (
            "It shall log in users. It shall record the time.",
            "It shall log in users and record the time.",
        ),
        ("Open until 3:00.", "Open until 15:00."),
        ("Closed from 24:00.", "Closed from 00:00."),
        ("Open until 15:00 CET.", "Open until 14:00 UTC."),
        ("Call by 12:00.", "Call by noon."),
        ("Call by 17:00.", "Call by the end of the working day."),
        ("Check it monthly.", "Check it every 30 days."),
        ("Check it monthly.", "Check it every 4 weeks."),
        ("Check it twice a year.", "Check it every 6 months."),
        ("Check it once a year.", "Check it every 12 months."),
        ("Meet every second week.", "Meet every fortnight."),
        ("Make 3 checks every 2 hours.", "Make 6 checks every 4 hours."),
        ("Pay 50 euros daily.", "Pay 350 euros weekly."),
        ("Check it every 5 days.", "Check it at intervals of 5 days."),
        ("Follow the terms.", "Follow the terms and conditions."),
        ("Accept cards.", "Accept cards and not cash."),
        ("A quorum shall vote.", "A quorum, or minimum number, shall vote."),
        ("The CISO signs and files it.", "The CISO, the head of security, signs and files it."),
        ("The CISO and the board sign.", "The CISO, the head of security, and the board sign."),
        ("Keep paper and glass.", "Keep paper and brown glass."),
        ("Reports shall be sent.", "Reports shall be sent without exception."),
        (
            "It shall record the time. It shall log in users.",
            "It shall log in users and record the time.",
        ),
        ("Each guard shall open one door.", "One door shall be opened by each guard."),
        ("The fee (EUR) is fixed.", "The fee is fixed."),
        # Different, but the rules cannot be sure of it. Hiding the change would be wrong.
        ("Meet half-yearly.", "Meet yearly."),
        ("The buyer shall pay the seller.", "The seller shall pay the buyer."),
        ("The buyer shall bear the costs.", "The costs shall be borne by the seller."),
        ("Staff shall open doors.", "Doors shall be closed by staff."),
        ("Accept cards or cash.", "Accept cards and cash and vouchers."),
        ("The fee (EUR) is fixed.", "The fee (USD) is fixed."),
        ("Encrypt US data.", "Encrypt us data."),
        ("Stay above -5 degrees.", "Stay above 5 degrees."),
        ("Use version 1.2.3.", "Use version 1.3.0."),
        ("Reply within 5 seconds.", "Reply after 5 seconds."),
        ("Users, who are staff, may enter.", "Users who are staff may enter."),
        ("Show a card or a badge and a key.", "Show a card, or a badge and a key."),
        ("If idle, it shall warn and lock.", "It shall warn and lock if idle."),
        ("Before approval, it shall not send.", "It shall not send before approval."),
        ("Do not enter if idle more than 9 days.", "Do enter if idle at most 9 days."),
        ("Wait 5 minutes, then 10 minutes.", "Wait 7 minutes and then another 12 minutes."),
        # Nobody can tell.
        ("Sessions should end within a reasonable time.", "Sessions should end promptly."),
        (
            "The system shall ask drivers to log out immediately.",
            "The system shall immediately ask drivers to log out.",
        ),
        (
            "The system shall immediately ask drivers to log out.",
            "The system shall ask drivers immediately to log out.",
        ),
        (
            "Auditors shall discuss orders received without delay.",
            "Auditors shall discuss without delay orders received.",
        ),
        (
            "Staff shall report immediately dangerous faults.",
            "Staff shall report dangerous faults immediately.",
        ),
        (
            "Staff shall stop immediately reported trains.",
            "Staff shall immediately stop reported trains.",
        ),
        (
            "Staff shall clean immediately after the shift.",
            "Staff shall immediately clean after the shift.",
        ),
        (
            "Plans shall be sent in advance of the meeting.",
            "Plans shall be sent of the meeting in advance.",
        ),
        (
            "Staff and visitors with a badge may enter.",
            "Visitors and staff with a badge may enter.",
        ),
        (
            "New suppliers and customers shall be checked.",
            "New customers and suppliers shall be checked.",
        ),
        (
            "Employees and their guests may use the canteen.",
            "Guests and their employees may use the canteen.",
        ),
        (
            "Orders shall be picked by size and weight.",
            "Orders shall be picked by weight and size.",
        ),
        (
            "Pallets shall be stacked and counted.",
            "Pallets shall be counted and stacked.",
        ),
        (
            "The clerk is asked to stack and count.",
            "The clerk is asked to count and stack.",
        ),
        (
            "The fees for cards and transfers are 1 and 2 euros.",
            "The fees for transfers and cards are 1 and 2 euros.",
        ),
        (
            "Staff and visitors shall use the red and blue door.",
            "Visitors and staff shall use the red and blue door.",
        ),
        (
            "Priority is given to the clerk and the driver.",
            "Priority is given to the driver and the clerk.",
        ),
        (
            "The valve shall be closed. The office shall be called.",
            "The office shall be called. The valve shall be closed.",
        ),
        (
            "Each rack holds one pallet.",
            "Each rack holds only one pallet.",
        ),
        (
            "The room is used exclusively by staff.",
            "The room is only used exclusively by staff.",
        ),
        (
            "The printer shall be repaired.",
            "The printer shall be fixed.",
        ),
        (
            "The supervisor shall sign the note.",
            "The manager shall sign the note.",
        ),
        (
            "The clerk sends the weekly report.",
            "The clerk sends the report.",
        ),
        (
            "Plants shall be watered regularly.",
            "Plants shall be watered every week.",
        ),
        (
            "The team checks returns.",
            "The team checks returns by the team.",
        ),
        (
            "A letter shall confirm the order.",
            "A letter shall confirm the order in writing.",
        ),
        (
            "Posters need the approval of the manager.",
            "Posters need the prior approval of the manager.",
        ),
        (
            "Orders are made before noon and checked.",
            "Orders are checked after noon and made.",
        ),
    ],
)
def test_the_rules_abstain_instead_of_guessing(old: str, new: str) -> None:
    for first, second in ((old, new), (new, old)):
        result = assess(first, second)
        assert result.verdict == "uncertain"
        assert not any(item.material for item in result.differences)


def test_swapped_amounts_are_a_change() -> None:
    result = assess(
        "Dim after 10 minutes and stop after 30 minutes.",
        "Dim after 30 minutes and stop after 10 minutes.",
    )
    assert [item.direction for item in result.differences] == ["higher", "lower"]


def test_a_proven_change_does_not_hide_other_wording() -> None:
    """`explained` tells the reader that the list is not everything."""
    alone = assess("Staff should wear badges.", "Staff shall wear badges.")
    mixed = assess("Staff should wear badges.", "Guards shall wear badges.")
    assert (alone.verdict, alone.explained) == ("material", True)
    assert (mixed.verdict, mixed.explained) == ("material", False)
    assert assess("Guests may smoke.", "Guests shall not smoke.").explained


def test_a_longer_list_is_fully_explained() -> None:
    """Commas and "and" moved only because the list became longer."""
    result = assess("Keep a phone and a badge.", "Keep a phone, a badge and a key.")
    assert (result.verdict, result.explained) == ("material", True)
    mixed = assess("Keep a phone and a badge.", "Carry a phone, a badge and a key.")
    assert mixed.verdict == "uncertain"


def test_equal_text_needs_no_rules() -> None:
    assert assess("Anything at all", "Anything at all") == Assessment("non_material", (), True)


def test_quotes_give_the_exact_place_in_the_original() -> None:
    source = (
        "\ufeff# R\r\n\r\n## R-1 Caf\u00e9\r\n\r\nSessions **should** end after\r\n"
        "_60_ minutes. Warn after [60 minutes](http://x.test/60).\r\n"
    )
    [old] = parse_requirements(source.encode(), "markdown").requirements
    new = requirement("Sessions shall end after 15 minutes. Warn after 15 minutes.")
    quotes = [item.old for item in assess_change(old, new).differences if item.old]
    slices = {
        (quote.text, source[quote.char_start : quote.char_end], quote.line_start, quote.line_end)
        for quote in quotes
    }
    assert ("should", "should", 5, 5) in slices
    assert ("60 minutes", "60_ minutes", 6, 6) in slices
    assert ("60 minutes", "60 minutes", 6, 6) in slices


def test_an_unclear_place_is_quoted_as_the_whole_requirement() -> None:
    source = "Keep [it](http://x.test/?q=5 days) for 5 days."
    old = Requirement(None, None, (), source, "Keep it for 5 days.", 10, 10 + len(source), 3, 3)
    [item] = assess_change(old, requirement("Keep it for 6 days.")).differences
    assert item.old == Quote("5 days", 10, 10 + len(source), 3, 3)


WORDS = (
    "the a user system shall must should may not never no if when unless after before within at "
    "most least more than up to exceed 5 10 60 1.5 1,000 minutes hour days percent % $ or and , . "
    "; ( ) - between per every each twice one 2027-03-05 5 March 2027 required is are lock log "
    "logged by only with approval cards cash or times daily monthly year 3:00 15:00 8 am "
    "pm CET (LU) users"
).split()


def test_rules_that_hold_for_any_text() -> None:
    generator = random.Random(7)  # noqa: S311 - repeatable test data, not a secret
    opposite = {"higher": "lower", "lower": "higher", "stronger": "weaker", "weaker": "stronger"}
    verdicts = set()
    for _ in range(4000):
        words = generator.choices(WORDS, k=generator.randint(1, 14))
        other = list(words)
        for _ in range(generator.randint(0, 3)):
            place = generator.randrange(len(other) + 1)
            other[place : place + generator.randint(0, 2)] = generator.choices(WORDS, k=1)
        old, new = " ".join(words), " ".join(other)
        result, back = assess(old, new), assess(new, old)
        verdicts.add(result.verdict)
        assert result.verdict == back.verdict, (old, new)
        assert sorted(map(str, map(shown, result.differences))) == sorted(
            str((kind, before, after, direction and opposite[direction]))
            for kind, after, before, direction in map(shown, back.differences)
        ), (old, new)
        proven = any(item.material for item in result.differences)
        assert proven == (result.verdict == "material")
        for item in result.differences:
            assert item.old or item.new
            for quote, text in ((item.old, old), (item.new, new)):
                assert quote is None or text[quote.char_start : quote.char_end] == quote.text
    assert verdicts == {"material", "non_material", "uncertain"}


@pytest.mark.parametrize(
    "piece",
    [
        "5 minutes ",
        "not ",
        "a. ",
        "shall log. ",
        "2027-03-05 ",
        "1,000",
        "if x, ",
        "- ",
        "1 to ",
        "not more than ",
        "* ",
        "\u00e9",
        "5 or ",
        "a and ",
        "a, ",
        "log and b, ",
        "every 5 days ",
        "12:00 ",
        "twice a ",
        "by a ",
        "A (A) ",
    ],
)
def test_hostile_text_finishes_quickly(piece: str) -> None:
    started = time.perf_counter()
    for size in (19_000, 200_000):
        text = piece * (size // len(piece))
        assess(text + "should 5 days", text + "shall 6 days")
    assert time.perf_counter() - started < 5


def test_long_requirements_are_left_to_a_person() -> None:
    filler = "word " * 5_000
    assert assess(filler + "5 days", filler + "6 days") == Assessment("uncertain")
