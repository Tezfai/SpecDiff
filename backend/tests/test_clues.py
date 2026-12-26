import pytest

from specdiff.compare.clues import (
    MAX_AMOUNTS,
    MAX_WORDS,
    SUBJECT_WEIGHT,
    Clue,
    find_clues,
    names_of,
)


def queries(clues: tuple[Clue, ...], kind: str) -> set[str]:
    return {part for clue in clues if clue.kind == kind for part in clue.query.split(" | ")}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("after 60 minutes", {"60<->minutes", "minutes<->60", "1<->hours", "3600", "3600000"}),
        ("within 14 days", {"14<->days", "2<->weeks", "two<->weeks", "336<->hours"}),
        ("after 4.5 hours", {"4<->5<->hours", "270", "16200"}),
        ("for 12 months", {"12<->months", "1<->years", "365<->days"}),
        ("for 180 days", {"6<->months", "six<->months", "180"}),
        ("up to 5 euros", {"5<->euro", "500"}),
        ("at most 30 kg", {"30<->kg", "30000"}),
        ("between 2 and 4 hours", {"2<->hours", "4<->hours"}),
    ],
)
def test_amounts_are_looked_for_as_code_writes_them(text: str, expected: set[str]) -> None:
    assert expected <= queries(find_clues([text], []), "amount")


def test_a_one_letter_unit_counts_only_right_after_its_number() -> None:
    found = queries(find_clues(["after 60 minutes"], []), "amount")
    assert "60<->m" in found
    assert not found & {"m<->60", "60<2>m"}  # `m = 60` can be anything.


def test_a_small_number_alone_needs_the_unit_of_the_requirement() -> None:
    assert queries(find_clues(["after 60 minutes"], []), "number") == {"60"}
    assert queries(find_clues(["at most 3 times"], []), "number") == {"3", "three"}
    assert queries(find_clues(["0.20 euros per day"], []), "number") == {"0<->2", "20"}
    assert queries(find_clues(["after 1 hour"], []), "number") == {"1"}  # Not "one of them".


def test_times_after_a_number_is_not_a_word_to_look_for() -> None:
    clues = find_clues(["Retry at most 3 times."], [])
    assert [clue.text for clue in clues if clue.kind == "word"] == ["Retry"]


def test_the_earlier_amount_is_looked_for() -> None:
    change = (["Wait 60 seconds."], ["Wait 90 seconds."])
    assert [clue.text for clue in find_clues(*change) if clue.kind == "amount"] == ["60 seconds"]
    added = find_clues([], change[1])
    assert [clue.text for clue in added if clue.kind == "amount"] == ["90 seconds"]


def test_words_of_both_versions_and_of_the_heading_are_looked_for() -> None:
    clues = find_clues(["Users shall log in."], ["Staff shall log in."], ["Access for a user"])
    assert [(clue.text, clue.weight) for clue in clues] == [
        ("Users", 1.0),
        ("log", 1.0),
        ("Staff", 1.0),
        ("Access", SUBJECT_WEIGHT),
    ]


def test_an_amount_and_its_number_are_named_as_they_were_found() -> None:
    clues = find_clues(["At most 1,200 requests in 5 minutes."], [])
    names = [(clue.kind, clue.text) for clue in clues if clue.kind != "word"]
    assert names == [("amount", "1,200 requests"), ("amount", "5 minutes"), ("number", "5")]
    assert names_of(clues) == ("requests", "1,200 requests", "5 minutes")


def test_long_texts_give_a_limited_number_of_clues() -> None:
    words = " ".join(f"w{chr(97 + i // 26)}{chr(97 + i % 26)}x" for i in range(500))
    amounts = " and ".join(f"{i} minutes" for i in range(100, 200))
    clues = find_clues([f"{words}. {amounts}."], [])
    assert sum(clue.kind == "word" for clue in clues) == MAX_WORDS
    assert sum(clue.kind == "amount" for clue in clues) == MAX_AMOUNTS


def test_text_without_words_gives_no_clues() -> None:
    assert find_clues(["--- !!! ---"], [""]) == ()
