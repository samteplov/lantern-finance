"""Lantern's name and chart colours (the "Harbor" palette) for charts whose colours the
server picks: asset classes, the cash-flow Sankey, investment flows.

Keep these equal to ``app/static/js/brand-colors.js`` (tests/test_brand.py
checks). Category colours are user data and don't come from here.
"""

# The product name, in page titles, the sidebar, the login page and the API docs.
APP_NAME = "Lantern"

PRIMARY = "#5b8fd6"   # harbor blue
ACCENT = "#f2b544"    # lantern amber
GOOD = "#38b26b"      # income, assets
BAD = "#e35d5d"       # spending, debts, withdrawals
NEUTRAL = "#8193ab"   # slate

VIOLET = "#9b7fd1"
TEAL = "#3fb6c6"
ORANGE = "#e08a4f"
PINK = "#d46fa0"
LIME = "#a3c25a"

# A lighter blue for the one place two blues meet (payroll next to retirement).
SKY = "#8fb4e6"
TAN = "#b08968"

# Distinct series colours, in order. No green or red: in a pie of accounts or
# holdings those would read as income and debt.
SERIES = (PRIMARY, ACCENT, VIOLET, TEAL, ORANGE, NEUTRAL, PINK, LIME, SKY, TAN)
# Light slate for "not applicable" slices.
PALE = "#b3bfcd"
# Mint for money left over in the cash-flow Sankey.
MINT = "#7fd1ae"
