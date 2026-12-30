import asyncio
import uuid
from datetime import timedelta

from app.models.category_rule import CategoryRule
from app.services.categorizer import Categorizer, InvalidRulePatternError, validate_rule_pattern
from app.timeutils import utcnow


def make_rule(category_id, pattern, match_type="contains", is_exclusion=False, priority=100, created_at=None):
    return CategoryRule(
        id=uuid.uuid4(),
        category_id=category_id,
        pattern=pattern,
        match_type=match_type,
        is_exclusion=is_exclusion,
        priority=priority,
        created_at=created_at or utcnow(),
    )


class FakeTransaction:
    def __init__(self, description, category_id=None, auto_categorized=False):
        self.description = description
        self.category_id = category_id
        self.auto_categorized = auto_categorized


# --- Pure matching logic ---


def test_contains_match():
    cat = uuid.uuid4()
    rules = [make_rule(cat, "starbucks")]
    assert Categorizer._match_category_id("SQ *STARBUCKS #123", rules) == cat


def test_word_boundary_avoids_false_substring_match():
    cat = uuid.uuid4()
    rules = [make_rule(cat, "76", match_type="word")]
    assert Categorizer._match_category_id("SHELL OIL 7601 MAIN ST", rules) is None
    assert Categorizer._match_category_id("76 GAS STATION", rules) == cat


def test_starts_with_and_exact():
    cat = uuid.uuid4()
    assert Categorizer._match_category_id("AMAZON.COM", [make_rule(cat, "amazon", match_type="starts_with")]) == cat
    assert Categorizer._match_category_id("XAMAZON", [make_rule(cat, "amazon", match_type="starts_with")]) is None
    assert Categorizer._match_category_id("Netflix", [make_rule(cat, "netflix", match_type="exact")]) == cat
    assert Categorizer._match_category_id("Netflix Inc", [make_rule(cat, "netflix", match_type="exact")]) is None


def test_regex_match():
    cat = uuid.uuid4()
    rules = [make_rule(cat, r"^AMZN\*\w+", match_type="regex")]
    assert Categorizer._match_category_id("AMZN*ABC123", rules) == cat
    assert Categorizer._match_category_id("NOT AMZN THING", rules) is None


def test_exclusion_blocks_its_own_category_even_with_a_higher_priority_include_match():
    shopping = uuid.uuid4()
    rules = [
        make_rule(shopping, "amazon", priority=1),
        make_rule(shopping, "amazon prime", is_exclusion=True),
    ]
    assert Categorizer._match_category_id("AMAZON PRIME VIDEO", rules) is None
    assert Categorizer._match_category_id("AMAZON.COM ORDER", rules) == shopping


def test_exclusion_does_not_block_other_categories():
    groceries, restaurants = uuid.uuid4(), uuid.uuid4()
    rules = [
        make_rule(groceries, "whole foods", priority=1),
        make_rule(restaurants, "whole foods market cafe", is_exclusion=True),
    ]
    # The exclusion only blocks *its own* category (restaurants); groceries'
    # include rule is unaffected and still wins.
    assert Categorizer._match_category_id("WHOLE FOODS MARKET CAFE", rules) == groceries


def test_priority_lower_number_wins():
    a, b = uuid.uuid4(), uuid.uuid4()
    rules = [make_rule(a, "amazon", priority=10), make_rule(b, "amazon", priority=5)]
    assert Categorizer._match_category_id("AMAZON.COM", rules) == b


def test_priority_tie_broken_by_longer_pattern():
    generic, specific = uuid.uuid4(), uuid.uuid4()
    rules = [
        make_rule(generic, "amazon", priority=10),
        make_rule(specific, "amazon prime video", priority=10),
    ]
    assert Categorizer._match_category_id("AMAZON PRIME VIDEO SUBSCRIPTION", rules) == specific


def test_priority_and_length_tie_broken_by_created_at():
    first, second = uuid.uuid4(), uuid.uuid4()
    now = utcnow()
    rules = [
        make_rule(second, "amazon", priority=10, created_at=now + timedelta(seconds=1)),
        make_rule(first, "amazon", priority=10, created_at=now),
    ]
    assert Categorizer._match_category_id("AMAZON.COM", rules) == first


def test_no_match_returns_none():
    assert Categorizer._match_category_id("UNKNOWN MERCHANT", [make_rule(uuid.uuid4(), "starbucks")]) is None


def test_validate_rule_pattern_rejects_invalid_regex():
    try:
        validate_rule_pattern("regex", "([")
        assert False, "expected InvalidRulePatternError"
    except InvalidRulePatternError:
        pass


def test_validate_rule_pattern_ignores_non_regex_types():
    validate_rule_pattern("contains", "([")  # should not raise


# --- DB-touching methods, following the CaptureSession/FakeResult convention from test_calculations.py ---


class FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return FakeScalars(self._rows)


class CaptureSession:
    def __init__(self, results):
        self.results = list(results)
        self.statements = []
        self.committed = False

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0)

    async def commit(self):
        self.committed = True


def test_recategorize_all_transactions_targets_null_or_auto_categorized():
    groceries = uuid.uuid4()
    other_category = uuid.uuid4()
    txn_uncategorized = FakeTransaction("WALMART", category_id=None, auto_categorized=False)
    txn_stale_auto = FakeTransaction("COSTCO", category_id=other_category, auto_categorized=True)

    db = CaptureSession(
        [
            FakeResult([make_rule(groceries, "walmart"), make_rule(groceries, "costco")]),  # _load_rules()
            FakeResult([txn_uncategorized, txn_stale_auto]),  # select where NULL or auto_categorized
        ]
    )
    count = asyncio.run(Categorizer(db).recategorize_all_transactions())

    assert count == 2
    assert txn_uncategorized.category_id == groceries and txn_uncategorized.auto_categorized is True
    assert txn_stale_auto.category_id == groceries and txn_stale_auto.auto_categorized is True
    assert db.committed is True


def test_recategorize_all_transactions_clears_stale_match_when_rule_removed():
    groceries = uuid.uuid4()
    txn_stale_auto = FakeTransaction("SOME OLD MERCHANT", category_id=groceries, auto_categorized=True)

    db = CaptureSession(
        [
            FakeResult([]),  # no rules left
            FakeResult([txn_stale_auto]),
        ]
    )
    count = asyncio.run(Categorizer(db).recategorize_all_transactions())

    assert count == 1
    assert txn_stale_auto.category_id is None
    assert txn_stale_auto.auto_categorized is False


def test_recategorize_all_transactions_leaves_no_change_uncommitted():
    db = CaptureSession(
        [
            FakeResult([]),
            FakeResult([]),
        ]
    )
    count = asyncio.run(Categorizer(db).recategorize_all_transactions())

    assert count == 0
    assert db.committed is False
