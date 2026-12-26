import time

import analyze


def test_extract_json_keeps_first_to_last_brace_behavior():
    assert analyze.extract_json('prefix {"widget": "softmax"} suffix') == {"widget": "softmax"}
    assert analyze.extract_json('{"a": 1} trailing {"b": 2}') is None
    assert analyze.extract_json("no braces here") is None
    assert analyze.extract_json("} reversed {") is None
    assert analyze.extract_json("{}") == {}


def test_extract_json_stays_linear_on_long_unclosed_input():
    text = "{" * 20000 + "x"
    started = time.perf_counter()
    assert analyze.extract_json(text) is None
    assert time.perf_counter() - started < 1.0
    payload = '{"text": "' + "a" * 200000 + '"}'
    assert analyze.extract_json(payload) == {"text": "a" * 200000}
