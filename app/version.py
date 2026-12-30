"""The app's version, shown in Settings and written into data exports.

Kept equal to pyproject.toml's version (tests/test_data_export.py checks it);
a release bumps both. pyproject.toml isn't copied into the Docker image, so the
running app reads this instead.
"""
import os

__version__ = "0.3.0"

# The deployed build (`git describe`, e.g. v0.2.0 or v0.2.0-3-gabc1234), set
# by scripts/deploy.sh through the Docker build (ENG-12); "dev" otherwise.
BUILD = os.environ.get("APP_BUILD", "dev")
