from textutils import is_admin, parse_tags, should_retry, slugify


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


def test_is_admin_true():
    assert is_admin("admin") is True


def test_is_admin_false():
    assert is_admin("viewer") is False


def test_slugify_basic():
    assert slugify(["Hello", " World "]) == "hello-world"


def test_slugify_single():
    assert slugify(["Acute"]) == "acute"
