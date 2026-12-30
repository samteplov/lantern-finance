"""Regex rules can't freeze the app (ROADMAP B-10).

Python's `re` can't be interrupted and holds the GIL, so a rule such as
(a+)+$ matched against a long description stalled every request. Matching
now has a time limit, and patterns that can't meet it are refused on save.
"""
import time
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Category, CategoryRule
from app.services import categorizer
from app.services.categorizer import (
    Categorizer,
    InvalidRulePatternError,
    RegexTimeout,
    regex_search,
    validate_rule_pattern,
)
from tests.test_categorizer import make_rule

# Patterns that still backtrack exponentially in the `regex` engine. (It
# handles many textbook cases such as (\d+)+x in linear time.)
SLOW = ["(a+)+$", "(a|aa)+$", "(x+x+)+y", "(1+)+$"]
NORMAL = ["^amzn", "starbucks|dunkin", "\\d{4}", "costco\\s+gas", "^(?:uber|lyft)\\b", "(?i)TARGET\\s*#\\d+",
          "[a-z]+ mkt", "^pos\\s+\\d{2}/\\d{2}"]


@pytest.mark.parametrize("pattern", SLOW)
def test_slow_patterns_are_refused_on_save(pattern):
    with pytest.raises(InvalidRulePatternError, match="takes too long"):
        validate_rule_pattern("regex", pattern)


@pytest.mark.parametrize("pattern", NORMAL)
def test_normal_patterns_are_still_accepted(pattern):
    validate_rule_pattern("regex", pattern)


def test_invalid_pattern_message_is_unchanged():
    with pytest.raises(InvalidRulePatternError, match="Invalid regex pattern"):
        validate_rule_pattern("regex", "([")


@pytest.mark.parametrize("pattern, text, expected", [
    ("^amzn", "AMZN Mktp US", True), ("starbucks|dunkin", "DUNKIN #123", True), ("\\bgas\\b", "gasoline", False),
])
def test_regex_search_matches_like_re(pattern, text, expected):
    assert regex_search(pattern, text) is expected


def test_regex_search_times_out():
    started = time.monotonic()
    with pytest.raises(RegexTimeout):
        regex_search("(a+)+$", "a" * 5000 + "!")
    assert time.monotonic() - started < 2


def test_stored_slow_rule_is_skipped_and_other_rules_still_match(caplog):
    """A rule saved before this fix can't hang categorization."""
    slow_cat, good_cat = uuid.uuid4(), uuid.uuid4()
    slow = make_rule(slow_cat, "(a+)+$", match_type="regex", priority=1)
    good = make_rule(good_cat, "aaaa", match_type="contains", priority=50)
    include, exclude = Categorizer._split_and_sort_rules([slow, good])
    started = time.monotonic()
    for _ in range(200):
        assert Categorizer._match_prepared("a" * 5000 + "!", include, exclude) == good_cat
    assert time.monotonic() - started < 3  # one timeout, then the rule is skipped for the run
    assert sum("timed out" in r.message for r in caplog.records) == 1


def test_working_without_the_regex_package(monkeypatch):
    """An image that hasn't been rebuilt yet still categorizes as before."""
    monkeypatch.setattr(categorizer, "_regex", None)
    assert regex_search("^amzn", "AMZN Mktp") is True
    validate_rule_pattern("regex", "^amzn")
    with pytest.raises(InvalidRulePatternError):
        validate_rule_pattern("regex", "([")


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/rules.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def test_rule_route_refuses_a_slow_pattern(db):
    from app.routers.categories import router

    category = Category(name="Groceries")
    db.add(category)
    await db.commit()
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    web = TestClient(app)
    response = web.post(f"/categories/{category.id}/rules", data={"pattern": "(a+)+$", "match_type": "regex"})
    assert response.status_code == 400
    assert "takes too long" in response.text
    assert await db.scalar(select(func.count()).select_from(CategoryRule)) == 0

    response = web.post(f"/categories/{category.id}/rules", data={"pattern": "^amzn", "match_type": "regex"})
    assert response.status_code == 200
    assert await db.scalar(select(func.count()).select_from(CategoryRule)) == 1
