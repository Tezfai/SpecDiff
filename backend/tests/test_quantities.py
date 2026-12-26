import pytest

from specdiff.compare.quantities import Quantity, find_quantities


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("after 60 minutes", "duration", 3600),
        ("within 1 hour", "duration", 3600),
        ("in 3600 seconds", "duration", 3600),
        ("a 15-minute limit", "duration", 900),
        ("three weeks", "duration", 21 * 86400),
        ("within 300 milliseconds", "duration", 0.3),
        ("above 5,000 euros", "euro", 5000),
        ("below 11.5 volts", "volt", 11.5),
        ("at 95 percent", "percent", 95),
        ("at 95%", "percent", 95),
        ("renewed twice", "count", 2),
        ("TLS 1.2", "count", 1.2),
    ],
)
def test_one_quantity(text: str, kind: str, value: float) -> None:
    assert find_quantities(text) == (Quantity(kind, value),)


def test_months_and_years_are_not_converted_to_days() -> None:
    """Their length varies, so 12 months is 1 year, but neither is a number of days."""
    assert find_quantities("12 months") == find_quantities("1 year")
    assert find_quantities("1 month")[0].kind != find_quantities("30 days")[0].kind


def test_business_days_are_not_ordinary_days() -> None:
    assert find_quantities("10 business days") != find_quantities("10 days")


@pytest.mark.parametrize("text", ["", "no numbers", "one-time code", "SHA-256", "OAuth2", "R2D2"])
def test_names_are_not_quantities(text: str) -> None:
    assert find_quantities(text) == ()


def test_several_quantities_keep_their_order() -> None:
    found = find_quantities("Lock for 15 minutes after 5 attempts.")
    assert [(item.kind, item.value) for item in found] == [("duration", 900), ("attempt", 5)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5-10 minutes", Quantity("duration", 300, 600)),
        ("5 to 10 minutes", Quantity("duration", 300, 600)),
        ("between 80 and 90 percent", Quantity("percent", 80, 90)),
        ("$5 to $10", Quantity("dollar", 5, 10)),
        ("two to three copies", Quantity("copie", 2, 3)),
        ("31 March 2027", Quantity("date", 740071)),
        ("March 31, 2027", Quantity("date", 740071)),
        ("2027-03-31", Quantity("date", 740071)),
        ("the 1990s", Quantity("count", 1990)),
    ],
)
def test_ranges_and_dates(text: str, expected: Quantity) -> None:
    [found] = find_quantities(f"x {text} y")
    assert found == expected
    assert f"x {text} y"[found.start : found.end] == text.removeprefix("between ").removeprefix(
        "the "
    ).removesuffix("s" if text.startswith("the") else "")


@pytest.mark.parametrize("text", ["10 to 5 minutes", "ports 80 and 443", "31 February 2027"])
def test_what_only_looks_like_a_range_or_date(text: str) -> None:
    assert all(item.high is None and item.kind != "date" for item in find_quantities(text))


@pytest.mark.parametrize("text", ["version 1.2.3", "at 10:30", "open 24/7", "31/12/2027"])
def test_parts_of_other_notations_are_not_quantities(text: str) -> None:
    assert find_quantities(text) == ()
