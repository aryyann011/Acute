"""Regenerate the Tier-1 synthetic cases under benchmark/cases/ from the specs below.

Each case is a small pure-Python repo plus a seed patch (introduces one bug),
an expected-fix patch (restores the reference implementation), a symptom-only
bug report, and metadata. Existing Tier-2 cases are left untouched.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmark" / "cases"

CALC_CLEAN = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[middle - 1] + ordered[middle]) / 2
    return ordered[middle]


def count_between(values, lo, hi):
    return sum(1 for v in values if lo <= v <= hi)


def last_n(values, n):
    if n <= 0:
        return []
    return values[-n:]


def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
"""

CALC_TESTS = """import pytest

from calc import count_between, fibonacci, last_n, median


def test_median_odd():
    assert median([3, 1, 2]) == 2


def test_median_even():
    assert median([4, 1, 3, 2]) == 2.5


def test_median_empty():
    with pytest.raises(ValueError):
        median([])


def test_count_between_inclusive():
    assert count_between([1, 2, 3, 4, 5], 2, 4) == 3


def test_count_between_empty():
    assert count_between([], 0, 10) == 0


def test_last_n_basic():
    assert last_n([1, 2, 3, 4, 5], 2) == [4, 5]


def test_last_n_more_than_length():
    assert last_n([1, 2], 5) == [1, 2]


def test_last_n_zero():
    assert last_n([1, 2], 0) == []


def test_fibonacci_zero():
    assert fibonacci(0) == 0


def test_fibonacci_six():
    assert fibonacci(6) == 8


def test_fibonacci_negative():
    with pytest.raises(ValueError):
        fibonacci(-1)
"""

TEXT_CLEAN = """RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status in RETRYABLE


def parse_tags(text, tags=None):
    if tags is None:
        tags = []
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "admin"


def slugify(words):
    slugs = []
    for word in words:
        slugs.append(word.strip().lower())
    return "-".join(slugs)
"""

TEXT_TESTS = """from textutils import is_admin, parse_tags, should_retry, slugify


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
"""

INVENTORY_CLEAN = """class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return discounted


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"invalid quantity: {text!r}") from None


def withdraw(quantity, available):
    if quantity > available:
        raise InsufficientStock(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="USD"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
"""

INVENTORY_TESTS = """import pytest

from inventory import (
    InsufficientStock,
    apply_discount,
    parse_quantity,
    summarize,
    withdraw,
)


def test_apply_discount_all_items():
    assert apply_discount([100, 50], 10) == [90.0, 45.0]


def test_parse_quantity_valid():
    assert parse_quantity("7") == 7


def test_parse_quantity_invalid():
    with pytest.raises(ValueError):
        parse_quantity("seven")


def test_withdraw_ok():
    assert withdraw(3, 10) == 7


def test_withdraw_insufficient():
    with pytest.raises(InsufficientStock):
        withdraw(11, 10)


def test_summarize_default_currency():
    assert summarize([{"price": 2.5, "qty": 4}]) == "10.00 USD"


def test_summarize_eur():
    assert summarize([{"price": 2.5, "qty": 4}], "EUR") == "10.00 EUR"
"""

CALC_MEDIAN_BUGGY = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle]


def count_between(values, lo, hi):
    return sum(1 for v in values if lo <= v <= hi)


def last_n(values, n):
    if n <= 0:
        return []
    return values[-n:]


def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
"""

CALC_COUNT_BUGGY = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[middle - 1] + ordered[middle]) / 2
    return ordered[middle]


def count_between(values, lo, hi):
    return sum(1 for v in values if lo < v < hi)


def last_n(values, n):
    if n <= 0:
        return []
    return values[-n:]


def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
"""

CALC_LASTN_BUGGY = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[middle - 1] + ordered[middle]) / 2
    return ordered[middle]


def count_between(values, lo, hi):
    return sum(1 for v in values if lo <= v <= hi)


def last_n(values, n):
    if n <= 0:
        return []
    return values[-n - 1:]


def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
"""

CALC_FIB_BUGGY = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[middle - 1] + ordered[middle]) / 2
    return ordered[middle]


def count_between(values, lo, hi):
    return sum(1 for v in values if lo <= v <= hi)


def last_n(values, n):
    if n <= 0:
        return []
    return values[-n:]


def fibonacci(n):
    if n < 0:
        raise ValueError("n must be non-negative")
    a, b = 0, 1
    for _ in range(n - 1):
        a, b = b, a + b
    return a
"""

TEXT_RETRY_BUGGY = """RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status == 429 or status == 500 and status != 503


def parse_tags(text, tags=None):
    if tags is None:
        tags = []
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "admin"


def slugify(words):
    slugs = []
    for word in words:
        slugs.append(word.strip().lower())
    return "-".join(slugs)
"""

TEXT_DEFAULT_BUGGY = """RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status in RETRYABLE


def parse_tags(text, tags=[]):
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "admin"


def slugify(words):
    slugs = []
    for word in words:
        slugs.append(word.strip().lower())
    return "-".join(slugs)
"""

TEXT_ADMIN_BUGGY = """RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status in RETRYABLE


def parse_tags(text, tags=None):
    if tags is None:
        tags = []
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "Admin"


def slugify(words):
    slugs = []
    for word in words:
        slugs.append(word.strip().lower())
    return "-".join(slugs)
"""

TEXT_SLUG_BUGGY = """RETRYABLE = {429, 500, 503}


def should_retry(status):
    return status in RETRYABLE


def parse_tags(text, tags=None):
    if tags is None:
        tags = []
    for part in text.split(","):
        part = part.strip()
        if part:
            tags.append(part)
    return tags


def is_admin(role):
    return role == "admin"


def slugify(words):
    slugs = []
    previous = ""
    for word in words:
        slugs.append(previous.strip().lower())
        previous = word
    return "-".join(slugs)
"""

INV_DISCOUNT_BUGGY = """class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return prices


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"invalid quantity: {text!r}") from None


def withdraw(quantity, available):
    if quantity > available:
        raise InsufficientStock(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="USD"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
"""

INV_PARSE_BUGGY = """class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return discounted


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        return 0


def withdraw(quantity, available):
    if quantity > available:
        raise InsufficientStock(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="USD"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
"""

INV_WITHDRAW_BUGGY = """class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return discounted


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"invalid quantity: {text!r}") from None


def withdraw(quantity, available):
    if quantity > available:
        raise ValueError(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="USD"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
"""

INV_SUMMARY_BUGGY = """class InsufficientStock(Exception):
    pass


def apply_discount(prices, percent):
    discounted = []
    for price in prices:
        discounted.append(round(price * (1 - percent / 100), 2))
    return discounted


def parse_quantity(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"invalid quantity: {text!r}") from None


def withdraw(quantity, available):
    if quantity > available:
        raise InsufficientStock(f"cannot withdraw {quantity}, only {available} left")
    return available - quantity


def summarize(items, currency="EUR"):
    total = sum(item["price"] * item["qty"] for item in items)
    return f"{total:.2f} {currency}"
"""

CASES_SPEC = [
    {
        "id": "tier1_001_median_even",
        "repo_files": {"calc.py": CALC_CLEAN, "test_calc.py": CALC_TESTS},
        "changed_file": "calc.py",
        "buggy": CALC_MEDIAN_BUGGY,
        "category": "algorithm",
        "target_file": "calc.py",
        "target_function": "median",
        "notes": "even-length median returns upper middle instead of averaging",
        "bug": (
            "The median calculation is wrong for even-length inputs: for the list "
            "[4, 1, 3, 2] it returns 3 instead of 2.5. Odd-length inputs are fine."
        ),
    },
    {
        "id": "tier1_002_count_between_inclusive",
        "repo_files": {"calc.py": CALC_CLEAN, "test_calc.py": CALC_TESTS},
        "changed_file": "calc.py",
        "buggy": CALC_COUNT_BUGGY,
        "category": "boundary",
        "target_file": "calc.py",
        "target_function": "count_between",
        "notes": "inclusive range count uses exclusive comparisons",
        "bug": (
            "Counting values inside a numeric range excludes the endpoints: for "
            "[1, 2, 3, 4, 5] between 2 and 4 the count is 1, but it should be 3."
        ),
    },
    {
        "id": "tier1_003_retry_503",
        "repo_files": {"textutils.py": TEXT_CLEAN, "test_textutils.py": TEXT_TESTS},
        "changed_file": "textutils.py",
        "buggy": TEXT_RETRY_BUGGY,
        "category": "condition",
        "target_file": "textutils.py",
        "target_function": "should_retry",
        "notes": "operator precedence drops 503 from the retryable set",
        "bug": (
            "The HTTP client stops retrying on 503 Service Unavailable responses. "
            "429 and 500 are retried correctly."
        ),
    },
    {
        "id": "tier1_004_parse_tags_default",
        "repo_files": {"textutils.py": TEXT_CLEAN, "test_textutils.py": TEXT_TESTS},
        "changed_file": "textutils.py",
        "buggy": TEXT_DEFAULT_BUGGY,
        "category": "defaults",
        "target_file": "textutils.py",
        "target_function": "parse_tags",
        "notes": "mutable default argument leaks tags across calls",
        "bug": (
            "Tag parsing leaks state between calls: parsing an empty string right "
            "after parsing 'x' returns ['x'] instead of an empty list."
        ),
    },
    {
        "id": "tier1_005_last_n_boundary",
        "repo_files": {"calc.py": CALC_CLEAN, "test_calc.py": CALC_TESTS},
        "changed_file": "calc.py",
        "buggy": CALC_LASTN_BUGGY,
        "category": "boundary",
        "target_file": "calc.py",
        "target_function": "last_n",
        "notes": "slice start is off by one when n is smaller than the list",
        "bug": (
            "Returning the last N items of a list yields one extra item: asking for "
            "the last 2 of [1, 2, 3, 4, 5] gives [3, 4, 5] instead of [4, 5]."
        ),
    },
    {
        "id": "tier1_006_fibonacci_offbyone",
        "repo_files": {"calc.py": CALC_CLEAN, "test_calc.py": CALC_TESTS},
        "changed_file": "calc.py",
        "buggy": CALC_FIB_BUGGY,
        "category": "algorithm",
        "target_file": "calc.py",
        "target_function": "fibonacci",
        "notes": "iteration count is one short, so results lag by one step",
        "bug": (
            "The sequence helper is off by one: it returns 5 for input 6 when the "
            "expected answer is 8. Input 0 still returns 0."
        ),
    },
    {
        "id": "tier1_007_is_admin_case",
        "repo_files": {"textutils.py": TEXT_CLEAN, "test_textutils.py": TEXT_TESTS},
        "changed_file": "textutils.py",
        "buggy": TEXT_ADMIN_BUGGY,
        "category": "condition",
        "target_file": "textutils.py",
        "target_function": "is_admin",
        "notes": "role comparison is case-sensitive, so lowercase admin is denied",
        "bug": (
            "A user with the role 'admin' is treated as a non-admin, while the role "
            "'viewer' is correctly denied."
        ),
    },
    {
        "id": "tier1_008_slugify_stale_word",
        "repo_files": {"textutils.py": TEXT_CLEAN, "test_textutils.py": TEXT_TESTS},
        "changed_file": "textutils.py",
        "buggy": TEXT_SLUG_BUGGY,
        "category": "state",
        "target_file": "textutils.py",
        "target_function": "slugify",
        "notes": "loop appends the previous word, so output is shifted and first slot is empty",
        "bug": (
            "Turning a list of words into a hyphenated slug drops every word and "
            "returns an empty string for a single word."
        ),
    },
    {
        "id": "tier1_009_discount_returns_input",
        "repo_files": {"inventory.py": INVENTORY_CLEAN, "test_inventory.py": INVENTORY_TESTS},
        "changed_file": "inventory.py",
        "buggy": INV_DISCOUNT_BUGGY,
        "category": "state",
        "target_file": "inventory.py",
        "target_function": "apply_discount",
        "notes": "computed discount list is discarded and the original prices are returned",
        "bug": (
            "Applying a 10% discount to [100, 50] returns [100, 50] unchanged "
            "instead of [90.0, 45.0]."
        ),
    },
    {
        "id": "tier1_010_parse_quantity_swallowed",
        "repo_files": {"inventory.py": INVENTORY_CLEAN, "test_inventory.py": INVENTORY_TESTS},
        "changed_file": "inventory.py",
        "buggy": INV_PARSE_BUGGY,
        "category": "errors",
        "target_file": "inventory.py",
        "target_function": "parse_quantity",
        "notes": "invalid input is silently converted to 0 instead of raising",
        "bug": (
            "Entering a non-numeric quantity like 'seven' is silently accepted as 0 "
            "instead of being rejected with an error."
        ),
    },
    {
        "id": "tier1_011_withdraw_wrong_exception",
        "repo_files": {"inventory.py": INVENTORY_CLEAN, "test_inventory.py": INVENTORY_TESTS},
        "changed_file": "inventory.py",
        "buggy": INV_WITHDRAW_BUGGY,
        "category": "errors",
        "target_file": "inventory.py",
        "target_function": "withdraw",
        "notes": "over-withdrawal raises the wrong exception type",
        "bug": (
            "Withdrawing more than is available raises the wrong error type, so "
            "callers that handle the stock-specific error never see it."
        ),
    },
    {
        "id": "tier1_012_summarize_currency_default",
        "repo_files": {"inventory.py": INVENTORY_CLEAN, "test_inventory.py": INVENTORY_TESTS},
        "changed_file": "inventory.py",
        "buggy": INV_SUMMARY_BUGGY,
        "category": "defaults",
        "target_file": "inventory.py",
        "target_function": "summarize",
        "notes": "wrong default currency is used when the caller omits it",
        "bug": (
            "A receipt summary uses the wrong currency when none is requested: it "
            "prints '10.00 EUR' where '10.00 USD' is expected. Explicit currencies work."
        ),
    },
]


def run(cmd, cwd):
    result = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise RuntimeError(f"{cmd} failed in {cwd}: {result.stderr}")
    return result.stdout


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def main():
    CASES.mkdir(parents=True, exist_ok=True)

    for spec in CASES_SPEC:
        case_dir = CASES / spec["id"]
        if case_dir.exists():
            shutil.rmtree(case_dir)
        repo_dir = case_dir / "repo"
        for name, text in spec["repo_files"].items():
            write(repo_dir / name, text)

        gen = Path(tempfile.mkdtemp(prefix="casegen_"))
        try:
            run(["git", "-c", "core.autocrlf=false", "init", "-q"], gen)
            run(["git", "-c", "core.autocrlf=false", "config", "user.email", "bench@local"], gen)
            run(["git", "-c", "core.autocrlf=false", "config", "user.name", "bench"], gen)
            for name, text in spec["repo_files"].items():
                write(gen / name, text)
            run(["git", "-c", "core.autocrlf=false", "add", "-A"], gen)
            run(["git", "-c", "core.autocrlf=false", "commit", "-q", "-m", "clean"], gen)

            write(gen / spec["changed_file"], spec["buggy"])
            seed = run(["git", "-c", "core.autocrlf=false", "diff", "--no-color"], gen)
            write(case_dir / "seed.patch", seed)
            run(["git", "-c", "core.autocrlf=false", "add", "-A"], gen)
            run(["git", "-c", "core.autocrlf=false", "commit", "-q", "-m", "seed"], gen)

            write(gen / spec["changed_file"], spec["repo_files"][spec["changed_file"]])
            fix = run(["git", "-c", "core.autocrlf=false", "diff", "--no-color"], gen)
            write(case_dir / "expected_fix.patch", fix)
        finally:
            shutil.rmtree(gen, ignore_errors=True)

        write(case_dir / "bug.md", spec["bug"] + "\n")
        meta = {
            "tier": 1,
            "category": spec["category"],
            "difficulty": "easy",
            "target_file": spec["target_file"],
            "target_function": spec["target_function"],
            "notes": spec["notes"],
        }
        write(case_dir / "meta.json", json.dumps(meta, indent=2) + "\n")
        print(f"built {spec['id']}  seed={len(seed.splitlines())} lines  fix={len(fix.splitlines())} lines")


if __name__ == "__main__":
    main()
