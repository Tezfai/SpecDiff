import random
import time

from specdiff.compare.wording import WordMarker, compare_words, pair_equal_text
from specdiff.ingest.requirements import Requirement


def requirement(text: str, label: str | None = None) -> Requirement:
    return Requirement(label, None, (), text, text, 0, len(text), 1, 1)


def test_repeated_text_pairs_by_label_and_then_by_order() -> None:
    old = [requirement("x", "R-1"), requirement("x", "R-2"), requirement("x"), requirement("y")]
    new = [requirement("x", "R-2"), requirement("x", "R-9"), requirement("z")]
    assert pair_equal_text(old, new) == {1: 0, 0: 1}


def test_changed_words_are_marked_as_whole_phrases() -> None:
    old, new = compare_words("It should end after 60 minutes.", "It shall end after 1.5 hours.")
    assert [part.text for part in old if part.changed] == ["should", "60 minutes"]
    assert [part.text for part in new if part.changed] == ["shall", "1.5 hours"]


def test_word_differences_always_rebuild_both_texts() -> None:
    source = random.Random(1)  # noqa: S311 - test data, not security
    words = ["a", "b", " ", "  ", "60", ".", "é🔐", "-", "shall", "\n"]
    for _ in range(2000):
        texts = ["".join(source.choices(words, k=source.randint(0, 12))) for _ in range(2)]
        parts = compare_words(*texts)
        assert ["".join(part.text for part in side) for side in parts] == texts
        kept = ["".join(part.text for part in side if not part.changed) for side in parts]
        assert kept[0] == kept[1]


def test_hostile_texts_finish_quickly_and_say_what_was_skipped() -> None:
    """Long, repetitive requirements are the slowest case for word comparison."""
    marker = WordMarker()
    started = time.perf_counter()
    results = [marker.mark("a b " * 1000 + str(n), "b a " * 1000 + str(n)) for n in range(60)]
    assert time.perf_counter() - started < 10
    assert results[0] is not None
    assert results[-1] is None
