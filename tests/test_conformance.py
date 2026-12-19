"""All six parsers against the shared vectors and against each other."""
import pytest

from tracekit import fuzz, langs
from conftest import available, vectors


@pytest.mark.parametrize("lang", langs.LANGUAGES)
def test_parser_gives_the_expected_verdict_on_every_vector(lang):
    if not available(lang):
        pytest.skip(f"{lang} is not installed")
    cases = [(e, h) for e, h in vectors() if "\n" not in h]
    verdicts = fuzz.run_parsers([h for _, h in cases], [lang])[lang]
    for (expect, header), verdict in zip(cases, verdicts):
        assert verdict.startswith("ok ") == (expect == "ok"), (header, verdict)


@pytest.mark.parametrize("lang", langs.LANGUAGES)
def test_parser_prints_the_ids_it_read(lang):
    if not available(lang):
        pytest.skip(f"{lang} is not installed")
    header = "  cc-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-9a-extra\t"
    assert fuzz.run_parsers([header, "", "x"], [lang])[lang] == ["ok 0af7651916cd43dd8448eb211c80319c b7ad6b7169203331 9a", "invalid", "invalid"]


def test_all_languages_agree_on_generated_headers():
    present = [lang for lang in langs.LANGUAGES if available(lang)]
    headers = fuzz.generate(5000, seed=99)
    report = fuzz.compare(headers, fuzz.run_parsers(headers, present))
    assert report["disagreements"] == 0, report["examples"][:3]
    accepted = set(report["accepted"].values())
    assert len(accepted) == 1 and 500 < accepted.pop() < 4500, "the generator should produce a real mix of valid and invalid headers"


def test_generator_is_deterministic_and_single_line():
    a, b = fuzz.generate(500, seed=3), fuzz.generate(500, seed=3)
    assert a == b and a != fuzz.generate(500, seed=4)
    assert all("\n" not in h for h in a)


def test_compare_reports_who_is_alone():
    headers = ["h1", "h2", "h3"]
    verdicts = {"a": ["invalid", "ok x y 01", "invalid"], "b": ["invalid", "ok x y 01", "ok x y 01"], "c": ["invalid", "ok x y 00", "invalid"]}
    report = fuzz.compare(headers, verdicts)
    assert report["disagreements"] == 2                       # h2: c read different flags; h3: b alone accepts
    assert report["alone_in_its_verdict"] == {"a": 0, "b": 1, "c": 1}
    assert report["accepted"] == {"a": 1, "b": 2, "c": 1}
