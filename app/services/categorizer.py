import logging
import re
import uuid
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import Category, CategoryRule, Transaction
from app import brand

try:  # the `regex` package can interrupt a runaway match; `re` cannot (B-10)
    import regex as _regex
except ImportError:  # image not rebuilt yet: keep working, without the time limit
    _regex = None

logger = logging.getLogger(__name__)

# A user regex rule gets this long per description. Python's `re` can't be
# interrupted and holds the GIL, so a pattern like (a+)+$ froze the whole app
# while matching (ROADMAP B-10).
REGEX_TIMEOUT_SECONDS = 0.05
# Patterns are tried against these on save; one that can't finish within the
# limit is rejected before it is stored. Descriptions are at most 500
# characters (String(500)), so the probes are that long.
_PROBE_LENGTH = 500
_SLOW_PATTERN_PROBES = tuple(
    (unit * _PROBE_LENGTH)[:_PROBE_LENGTH - 1] + end
    for unit, end in (("a", "!"), ("1", "x"), (" ", "-"), ("x", "!"), ("ab", "!"), ("abc ", "!"))
)


class RegexTimeout(Exception):
    """A regex rule took longer than REGEX_TIMEOUT_SECONDS."""


def regex_search(pattern: str, text: str) -> bool:
    """Case-insensitive search, raising RegexTimeout when it runs too long.

    Raises re.error for an invalid pattern (both modules' errors are mapped).
    """
    if _regex is None:
        return re.search(pattern, text, re.IGNORECASE) is not None
    try:
        return _regex.search(pattern, text, _regex.IGNORECASE, timeout=REGEX_TIMEOUT_SECONDS) is not None
    except TimeoutError as exc:
        raise RegexTimeout(pattern) from exc
    except _regex.error as exc:
        # A pattern `re` accepts but `regex` rejects: keep the old behavior.
        try:
            return re.search(pattern, text, re.IGNORECASE) is not None
        except re.error:
            raise re.error(str(exc)) from exc


class InvalidRulePatternError(ValueError):
    """Raised when a rule pattern is invalid for its match type (e.g. a regex that doesn't compile)."""


def validate_rule_pattern(match_type: str, pattern: str) -> None:
    """Raise InvalidRulePatternError if a regex pattern fails to compile. No-op for other match types."""
    if match_type == CategoryRule.MATCH_REGEX:
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise InvalidRulePatternError(f"Invalid regex pattern: {exc}") from exc
        if _regex is not None:
            try:
                for probe in _SLOW_PATTERN_PROBES:
                    regex_search(pattern, probe)
            except RegexTimeout:
                raise InvalidRulePatternError(
                    "This regex pattern takes too long to match (nested repeats such as "
                    "(a+)+ can run for minutes). Simplify it, or use a Contains or Word rule."
                ) from None
            except re.error:
                pass  # compiled with `re` above; matching falls back to it


class Categorizer:
    def __init__(self, db: AsyncSession):
        self.db = db
        self._rules_cache: list[CategoryRule] | None = None
        self._prepared_cache: tuple[list[CategoryRule], list[CategoryRule]] | None = None

    async def _load_rules(self) -> list[CategoryRule]:
        if self._rules_cache is not None:
            return self._rules_cache
        result = await self.db.execute(select(CategoryRule))
        self._rules_cache = list(result.scalars().all())
        return self._rules_cache

    async def _load_prepared_rules(self) -> tuple[list[CategoryRule], list[CategoryRule]]:
        """(include_rules, exclusion_rules), split and sorted once per cache lifetime.

        The split/sort doesn't depend on any transaction description, so callers
        that match many descriptions against the same rule set (a sync run, a full
        recategorize pass) should reuse this instead of re-deriving it per description.
        """
        if self._prepared_cache is None:
            rules = await self._load_rules()
            self._prepared_cache = self._split_and_sort_rules(rules)
        return self._prepared_cache

    def invalidate_cache(self) -> None:
        self._rules_cache = None
        self._prepared_cache = None

    @staticmethod
    def _rule_matches(rule: CategoryRule, desc_lower: str, desc_stripped_lower: str, description: str) -> bool:
        pattern_lower = rule.pattern.strip().lower()
        if rule.match_type == CategoryRule.MATCH_CONTAINS:
            return pattern_lower in desc_lower
        if rule.match_type == CategoryRule.MATCH_WORD:
            return re.search(r"\b" + re.escape(pattern_lower) + r"\b", desc_lower) is not None
        if rule.match_type == CategoryRule.MATCH_STARTS_WITH:
            return desc_stripped_lower.startswith(pattern_lower)
        if rule.match_type == CategoryRule.MATCH_EXACT:
            return desc_stripped_lower == pattern_lower
        if rule.match_type == CategoryRule.MATCH_REGEX:
            if getattr(rule, "_timed_out", False):
                return False
            try:
                return regex_search(rule.pattern, description)
            except RegexTimeout:
                # Skip this rule for the rest of the run: one slow pattern must not
                # cost the time limit once per transaction.
                rule._timed_out = True
                logger.warning("Regex rule %s timed out and was skipped: %.100s", rule.id, rule.pattern)
                return False
            except re.error:
                # A stored pattern should always be valid (validated at write time), but
                # never let a corrupt one crash categorization.
                return False
        return False

    @staticmethod
    def _split_and_sort_rules(rules: list[CategoryRule]) -> tuple[list[CategoryRule], list[CategoryRule]]:
        """Split rules into (include_rules, exclusion_rules), with include_rules sorted
        by (priority asc, pattern length desc, created_at asc)."""
        exclusion_rules = [r for r in rules if r.is_exclusion]
        include_rules = sorted(
            (r for r in rules if not r.is_exclusion),
            key=lambda r: (r.priority, -len(r.pattern), r.created_at),
        )
        return include_rules, exclusion_rules

    @staticmethod
    def _match_prepared(
        description: str, include_rules: list[CategoryRule], exclusion_rules: list[CategoryRule]
    ) -> uuid.UUID | None:
        """Two-phase matching against an already-split/sorted rule set.

        Phase 1: any exclusion rule that matches blocks its category, unconditionally.
        Phase 2: include rules (already priority/specificity sorted) are tried in order;
        the first match whose category isn't blocked wins.
        """
        desc_lower = description.lower()
        desc_stripped_lower = description.strip().lower()

        blocked_categories = {
            rule.category_id
            for rule in exclusion_rules
            if Categorizer._rule_matches(rule, desc_lower, desc_stripped_lower, description)
        }

        for rule in include_rules:
            if rule.category_id in blocked_categories:
                continue
            if Categorizer._rule_matches(rule, desc_lower, desc_stripped_lower, description):
                return rule.category_id
        return None

    @staticmethod
    def _match_category_id(description: str, rules: list[CategoryRule]) -> uuid.UUID | None:
        """Two-phase matching over an unprepared rule list - pure and DB-free so it's
        directly unit-testable. Re-derives the split/sort on every call; callers that
        match many descriptions against the same rule set should call
        _split_and_sort_rules once and reuse _match_prepared instead (see categorize()
        and recategorize_all_transactions() below)."""
        include_rules, exclusion_rules = Categorizer._split_and_sort_rules(rules)
        return Categorizer._match_prepared(description, include_rules, exclusion_rules)

    async def categorize(self, description: str) -> uuid.UUID | None:
        """Auto-categorize a transaction based on its description."""
        include_rules, exclusion_rules = await self._load_prepared_rules()
        return self._match_prepared(description, include_rules, exclusion_rules)

    async def recategorize_all_transactions(self) -> int:
        """Re-run matching against every transaction that isn't protected by a manual
        choice: not category_locked, and either uncategorized or auto-categorized.
        A transaction the user deliberately set to Uncategorized is locked and is
        left alone. Returns the number
        of transactions changed - newly categorized, moved to a different category, or
        cleared because no rule matches it anymore.
        """
        self.invalidate_cache()
        include_rules, exclusion_rules = await self._load_prepared_rules()

        result = await self.db.execute(
            select(Transaction).where(
                Transaction.category_locked.is_(False),
                or_(Transaction.category_id.is_(None), Transaction.auto_categorized.is_(True)),
            )
        )
        transactions = result.scalars().all()

        changed_count = 0
        for txn in transactions:
            matched_category_id = self._match_prepared(txn.description, include_rules, exclusion_rules)
            if matched_category_id != txn.category_id:
                txn.category_id = matched_category_id
                txn.auto_categorized = matched_category_id is not None
                changed_count += 1

        if changed_count > 0:
            await self.db.commit()
        return changed_count


# Default categories with matching rule patterns for seeding
DEFAULT_CATEGORIES = [
    {
        "name": "Groceries",
        "color": brand.LIME,
        "rule_patterns": ["walmart", "costco", "safeway", "kroger", "whole foods", "trader joe", "grocery", "aldi", "publix"],
    },
    {
        "name": "Restaurants",
        "color": brand.ORANGE,
        "rule_patterns": ["restaurant", "mcdonald", "starbucks", "chipotle", "subway", "pizza", "doordash", "ubereats", "grubhub"],
    },
    {
        "name": "Gas & Fuel",
        "color": brand.ACCENT,
        "rule_patterns": ["shell", "chevron", "exxon", "mobil", "bp", "gas", "fuel", "76"],
    },
    {
        "name": "Utilities",
        "color": brand.PRIMARY,
        "rule_patterns": ["electric", "water", "gas bill", "utility", "pge", "edison", "power"],
    },
    {
        "name": "Internet & Phone",
        "color": brand.VIOLET,
        "rule_patterns": ["at&t", "verizon", "t-mobile", "comcast", "xfinity", "spectrum", "internet"],
    },
    {
        "name": "Subscriptions",
        "color": brand.PINK,
        "rule_patterns": ["netflix", "spotify", "hulu", "disney+", "hbo", "apple", "amazon prime", "youtube"],
    },
    {
        "name": "Shopping",
        "color": brand.TEAL,
        "rule_patterns": ["amazon", "target", "best buy", "home depot", "lowes", "ikea"],
    },
    {
        "name": "Transportation",
        "color": brand.SKY,
        "rule_patterns": ["uber", "lyft", "parking", "toll", "transit", "metro"],
    },
    {
        "name": "Healthcare",
        "color": brand.BAD,
        "rule_patterns": ["pharmacy", "cvs", "walgreens", "doctor", "hospital", "medical", "dental", "vision"],
    },
    {
        "name": "Insurance",
        "color": brand.NEUTRAL,
        "rule_patterns": ["insurance", "geico", "allstate", "state farm", "progressive"],
    },
    {
        "name": "Income",
        "color": brand.GOOD,
        "rule_patterns": ["payroll", "direct deposit", "salary", "wages", "paycheck"],
        # Income totals need spending off; the model defaults left both on, so a
        # fresh install showed $0 income (C-13).
        "include_in_income": True,
        "include_in_spending": False,
    },
    {
        "name": "Transfer",
        "color": brand.PALE,
        # No payment apps: those are usually real spending (C-12).
        "rule_patterns": ["transfer", "xfer"],
        "include_in_income": False,
        "include_in_spending": False,
    },
]


async def seed_default_categories(db: AsyncSession) -> None:
    """Seed default categories (with their matching rules) if none exist."""
    result = await db.execute(select(Category).limit(1))
    if result.scalar_one_or_none():
        return

    for cat_data in DEFAULT_CATEGORIES:
        category = Category(
            name=cat_data["name"],
            color=cat_data["color"],
            include_in_income=cat_data.get("include_in_income", False),
            include_in_spending=cat_data.get("include_in_spending", True),
        )
        db.add(category)
        await db.flush()
        for pattern in cat_data["rule_patterns"]:
            db.add(
                CategoryRule(
                    category_id=category.id,
                    pattern=pattern,
                    match_type=CategoryRule.MATCH_CONTAINS,
                    is_exclusion=False,
                    priority=100,
                )
            )

    await db.commit()
