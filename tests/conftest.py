"""Keep test collection independent of personal credentials in the local .env."""
import os

from cryptography.fernet import Fernet

from app.config import Settings, get_settings


def pytest_configure():
    # Production Compose supplies env vars; a developer's .env can also contain
    # unrelated Compose keys. Tests must not read that file or its bank secrets.
    Settings.model_config["env_file"] = None
    os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _default_app_timezone():
    """The household time zone (C-9) is process-wide; each test starts on the default."""
    from app.timeutils import set_app_timezone

    set_app_timezone(None)
    yield
    set_app_timezone(None)


@pytest.fixture(autouse=True)
def _fresh_ttl_cache():
    """The external-lookup cache is process-wide; keep tests independent."""
    from app.services import ttl_cache

    ttl_cache.clear()
    yield
    ttl_cache.clear()


@pytest.fixture(autouse=True)
def _category_tree_for_fake_sessions(monkeypatch):
    """Unit tests that feed db.execute a fixed list of fake results don't
    include the C-18 category-tree query; give them an empty tree (no
    subcategories, so nothing rolls up). Real sessions load the real tree."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services.category_rollup import CategoryTree

    real_load = CategoryTree.load.__func__

    async def load(cls, db):
        if isinstance(db, AsyncSession):
            return await real_load(cls, db)
        return cls({})
    monkeypatch.setattr(CategoryTree, "load", classmethod(load))
