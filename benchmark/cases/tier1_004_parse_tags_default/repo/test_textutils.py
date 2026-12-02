from textutils import parse_tags, should_retry


def test_should_retry_429():
    assert should_retry(429) is True


def test_should_retry_503():
    assert should_retry(503) is True


def test_should_retry_404():
    assert should_retry(404) is False


def test_parse_tags_returns_parsed():
    assert parse_tags("a, b ,c") == ["a", "b", "c"]


def test_parse_tags_default_not_shared():
    parse_tags("x")
    assert parse_tags("") == []
