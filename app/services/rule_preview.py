"""What a rule would match, before it's saved (ROADMAP UI-41).

Uses the categorizer's own matching (Categorizer._rule_matches) against every
transaction's original description, the text rules see. It doesn't model
priority against other rules; it answers "which transactions contain this?".
"""
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CategoryRule, Transaction
from app.services.categorizer import Categorizer, InvalidRulePatternError, validate_rule_pattern

SAMPLE_LIMIT = 5


@dataclass
class RulePreview:
    matched: int = 0
    locked: int = 0          # categorized by hand: a rule re-run leaves these alone
    already: int = 0         # already in the chosen category
    samples: list[str] = field(default_factory=list)
    error: str | None = None


async def preview_rule(db: AsyncSession, pattern: str, match_type: str,
                       category_id=None) -> RulePreview:
    pattern = (pattern or "").strip()
    if not pattern:
        return RulePreview()
    if match_type not in CategoryRule.ALL_MATCH_TYPES:
        return RulePreview(error="Choose a match type.")
    try:
        validate_rule_pattern(match_type, pattern)
    except InvalidRulePatternError as exc:
        return RulePreview(error=str(exc))
    rule = CategoryRule(pattern=pattern, match_type=match_type, is_exclusion=False, priority=100)
    rows = await db.execute(select(Transaction.description, Transaction.category_id, Transaction.category_locked))
    preview = RulePreview()
    seen = set()
    for description, txn_category, locked in rows:
        lower = description.lower()
        if not Categorizer._rule_matches(rule, lower, description.strip().lower(), description):
            continue
        preview.matched += 1
        if locked:
            preview.locked += 1
        if category_id is not None and txn_category == category_id:
            preview.already += 1
        key = lower.strip()
        if len(preview.samples) < SAMPLE_LIMIT and key not in seen:
            seen.add(key)
            preview.samples.append(description)
    if getattr(rule, "_timed_out", False):
        preview.error = "This pattern took too long to run and would be skipped."
    return preview


def suggest_pattern(description: str) -> str:
    """A starting "contains" pattern from a bank description: its first words,
    up to a store number, card digits or reference code ("SQ *BLUE BOTTLE #123
    SF" → "sq *blue bottle"). Words are kept as written, so the pattern is
    still a substring of the description."""
    kept = []
    for word in (description or "").split():
        if any(ch.isdigit() for ch in word) or word.startswith("#"):
            if kept:
                break
            continue
        kept.append(word.lower())
        if len(kept) == 3:
            break
    pattern = " ".join(kept)
    if pattern and pattern not in (description or "").lower():
        pattern = kept[0]  # the description had runs of spaces between the words
    return pattern or (description or "").strip().lower()[:40]
