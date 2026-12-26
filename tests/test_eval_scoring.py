"""Unit tests for the L1 eval scorer normalization in scripts/eval/run_eval.py.

Regression: thousands separators must not split a number token, so a gold
``154397 USD`` matches a summary containing ``154,397 USD`` (and vice versa).
"""

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "eval" / "run_eval.py"
_spec = importlib.util.spec_from_file_location("run_eval", _SCRIPT)
assert _spec is not None and _spec.loader is not None
run_eval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_eval)


def test_contains_matches_thousands_comma_in_summary() -> None:
    assert run_eval._contains("154397 USD", "the budget is 154,397 USD in total")
    assert run_eval._contains("176933 USD", "costed 176,933 USD overall")


def test_contains_matches_thousands_comma_in_gold() -> None:
    assert run_eval._contains("154,397 USD", "the budget is 154397 USD in total")


def test_contains_matches_multi_group_thousands() -> None:
    assert run_eval._contains("1234567 USD", "total 1,234,567 USD paid")


def test_match_memory_words_match_thousands_comma() -> None:
    assert run_eval._match("154397 USD", "Budget of 154,397 USD approved")
    assert run_eval._match("154,397 USD", "Budget of 154397 USD approved")


def test_non_digit_comma_still_separates_tokens() -> None:
    assert run_eval._tokens("hello,world") == {"hello", "world"}
    assert run_eval._norm("hello,world") == " hello world "


def test_unrelated_number_still_misses() -> None:
    assert not run_eval._contains("154397 USD", "the budget is 154398 USD in total")
    assert not run_eval._contains("154397 USD", "the budget is 154,398 USD in total")
