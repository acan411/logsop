from domain.parser import parse_bytes, parse_text

JAVA_LOG = """\
2026-12-01 10:00:00 [ERROR] app - boom
\tat com.example.Foo.bar(Foo.java:10)
\tat com.example.Main.main(Main.java:3)
2026-12-01 10:00:01 [INFO] app - recovered
"""


def test_java_stacktrace_kept_in_one_record():
    parsed = parse_text(JAVA_LOG, file="app.log")

    assert len(parsed.records) == 2
    first = parsed.records[0]
    assert first.start_line == 1
    assert first.end_line == 3
    assert "Foo.java:10" in first.text
    assert first.timestamp is not None
    assert parsed.records[1].start_line == 4
    assert parsed.approximate is False


def test_python_traceback_continuation():
    text = """\
2026-12-01 11:00:00 [ERROR] worker - job failed
Traceback (most recent call last):
  File "worker.py", line 12, in run
ValueError: bad payload
2026-12-01 11:00:01 [INFO] worker - retry
"""
    parsed = parse_text(text)

    assert len(parsed.records) == 2
    assert "ValueError: bad payload" in parsed.records[0].text
    assert parsed.records[1].start_line == 5


def test_gbk_fallback():
    content = "2026-12-01 12:00:00 [ERROR] 服务 - 连接被拒绝\n"
    parsed = parse_bytes(content.encode("gbk"))

    assert parsed.encoding == "gbk"
    assert "连接被拒绝" in parsed.records[0].text


def test_utf8_bom_decoded():
    parsed = parse_bytes(b"\xef\xbb\xbf2026-12-01 12:00:00 [INFO] ok\n")

    assert parsed.encoding == "utf-8"
    assert parsed.records[0].text.startswith("2026-12-01")


def test_no_timestamp_is_approximate():
    text = """\
line one
  continuation
line two
"""
    parsed = parse_text(text)

    assert parsed.approximate is True
    assert len(parsed.records) == 2
    assert parsed.records[0].end_line == 2
    assert "continuation" in parsed.records[0].text


def test_long_line_truncated():
    parsed = parse_text("2026-12-01 10:00:00 abcdefgh\n", max_line_chars=20)

    assert parsed.truncated_lines == 1
    assert len(parsed.records[0].lines[0]) == 20


def test_empty_input():
    parsed = parse_text("")

    assert parsed.records == ()
    assert parsed.total_lines == 0
