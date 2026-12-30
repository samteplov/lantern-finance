import asyncio
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.services.annual_reports import AnnualReportService
from app.routers.reports import templates
from tests.test_calculations import CaptureSession, FakeResult


def row(amount, **overrides):
    amount = Decimal(amount)
    values = dict(month=1, account_id='account', account_name='Checking', institution='Bank',
                  is_retirement=False, asset_class='cash', account_type='checking', show_transactions=True, category_id='food',
                  category_name='Food', include_in_income=True, include_in_spending=True,
                  investment_flow_type='none', signed=amount, credits=max(amount, Decimal(0)),
                  debits=max(-amount, Decimal(0)), transaction_count=1)
    return SimpleNamespace(**(values | overrides))


def test_annual_refunds_offset_across_months_and_accounts():
    report = AnnualReportService.summarize([
        row('-100'), row('30', month=2), row('20', account_id='second'),
        row('-10', category_id=None, category_name=None),
        row('500', category_id=None),  # Uncategorized credits are not income.
        row('1000', category_id='pay', include_in_spending=False),
        row('-900', show_transactions=False),
    ], 2)
    # C-15: each month floors per category and the year is the sum of its
    # months, so February's +30 refund no longer offsets January's spending.
    assert report['months'][0]['spending'] == Decimal('90')
    assert report['months'][1]['spending'] == 0
    assert report['total_spending'] == Decimal('90')
    assert report['total_income'] == Decimal('1000')
    assert report['income_less_spending'] == Decimal('910')


def test_account_contributions_include_hidden_account_display_and_separate_matches():
    rows = [row(amount, category_id=flow, include_in_spending=False,
                include_in_income=False, show_transactions=False, investment_flow_type=flow)
            for amount, flow in [('200', 'contribution'), ('50', 'employer_match'), ('-30', 'withdrawal')]]
    rows.append(row('75', account_id='retirement', is_retirement=True,
                    investment_flow_type='contribution', include_in_income=False, include_in_spending=False))
    report = AnnualReportService.summarize(rows, 1)
    assert report['flows'] == dict(contribution=Decimal('275'), employer_match=Decimal('50'),
                                   withdrawal=Decimal('30'), net=Decimal('295'))
    assert len(report['accounts']) == 2
    assert report['accounts'][0]['net'] == Decimal('220')
    assert report['total_income'] == report['total_spending'] == 0


@pytest.mark.parametrize('year,today,end,months', [
    (2026, date(2026, 10, 2), date(2026, 10, 2), 10),
    (2024, date(2026, 10, 2), date(2024, 12, 31), 12),
    (2024, date(2024, 2, 29), date(2024, 2, 29), 2),
])
def test_report_dates_filters_and_empty_render(year, today, end, months):
    db = CaptureSession([FakeResult()])
    report = asyncio.run(AnnualReportService(db).get_report(year, today))
    assert report['start'] == date(year, 1, 1)
    assert report['end'] == end
    assert len(report['months']) == months
    sql = str(db.statements[0]).lower()
    assert 'transactions.is_hidden = false' in sql
    assert 'transactions.is_transfer = false' in sql
    assert 'accounts.is_active = true' in sql
    assert end in db.statements[0].compile().params.values()
    html = templates.get_template('reports/annual.html').render(report=report, years=[year], request=Request({"type": "http", "headers": [], "path": "/reports/annual"}))
    assert 'No reportable transactions' in html
    assert 'Contributions by account' in html


def test_future_year_rejected():
    with pytest.raises(ValueError):
        asyncio.run(AnnualReportService(None).get_report(2027, date(2026, 10, 2)))


def test_populated_report_renders_and_escapes_names():
    report = AnnualReportService.summarize([
        row('-125', category_name='<script>bad</script>'),
        row('50', investment_flow_type='contribution', include_in_spending=False,
            include_in_income=False),
    ], 1) | dict(year=2026, start=date(2026, 1, 1), end=date(2026, 1, 31), is_ytd=True)
    html = templates.get_template('reports/annual.html').render(report=report, years=[2026], request=Request({"type": "http", "headers": [], "path": "/reports/annual"}))
    assert '$125.00' in html
    assert '$50.00' in html
    assert '&lt;script&gt;bad&lt;/script&gt;' in html
    assert '/accounts/account' in html


@pytest.mark.parametrize('overrides,expected', [
    ({'is_retirement': True, 'asset_class': 'stocks', 'account_type': 'investment'}, 'retirement'),
    ({'account_type': 'savings', 'asset_class': 'other'}, 'cash'),
    ({'account_type': 'investment', 'asset_class': 'stocks'}, 'stocks'),
    ({'account_type': 'investment', 'asset_class': 'other'}, 'stocks'),
    ({'account_type': 'investment', 'asset_class': 'bonds'}, 'bonds'),
    ({'account_type': 'investment', 'asset_class': 'mixed'}, 'mixed'),
])
def test_asset_group_precedence(overrides, expected):
    assert AnnualReportService.asset_group(row('1', **overrides)) == expected


def test_asset_groups_reconcile_to_account_totals():
    report = AnnualReportService.summarize([
        row('100', investment_flow_type='contribution', is_retirement=True),
        row('25', investment_flow_type='employer_match', is_retirement=True),
        row('60', investment_flow_type='contribution', account_id='cash'),
        row('-10', investment_flow_type='withdrawal', account_id='cash'),
    ], 1)
    groups = {g['id']: g for g in report['asset_groups']}
    assert groups['retirement']['net'] == 125
    assert groups['cash']['net'] == 50
    for key in ('contribution', 'employer_match', 'withdrawal', 'net'):
        assert sum(g[key] for g in groups.values()) == report['flows'][key]


def transaction_row(amount, *, month=1, category_id='food', flow='none',
                    spending=True, income=True, visible=True, retirement=False,
                    account_id='account'):
    txn = SimpleNamespace(date=date(2026, month, 2), amount=Decimal(amount),
                          category_id=category_id, display_description='<Refund>')
    account = SimpleNamespace(id=account_id, name='Account', institution='Bank',
                              is_retirement=retirement, asset_class='stocks',
                              account_type='investment', show_transactions=visible)
    category = (SimpleNamespace(name='Category', include_in_income=income,
                               include_in_spending=spending, investment_flow_type=flow)
                if category_id else None)
    return txn, account, category


def test_drilldown_refunds_and_floor_reconcile():
    db = CaptureSession([FakeResult(rows=[transaction_row('-100'), transaction_row('130', month=2),
                                          transaction_row('-20', category_id=None)])])
    detail = asyncio.run(AnnualReportService(db).get_drilldown(2026, 'spending', today=date(2026, 10, 2)))
    # C-15: January's 100 counts; February's 130 refund floors to 0 in its own month.
    assert detail['total'] == 120
    assert detail['adjustment'] == 130
    assert sum(t['effect'] for t in detail['transactions']) + detail['adjustment'] == detail['total']
    assert len(detail['transactions']) == 3
    html = templates.get_template('reports/partials/annual_drilldown.html').render(detail=detail)
    assert '&lt;Refund&gt;' in html
    assert 'Adjustment' in html


def test_drilldown_income_ignores_invisible_and_uncategorized_credits():
    db = CaptureSession([FakeResult(rows=[transaction_row('1000', spending=False),
                                          transaction_row('100', spending=False, visible=False),
                                          transaction_row('20', category_id=None)])])
    detail = asyncio.run(AnnualReportService(db).get_drilldown(2026, 'income', today=date(2026, 10, 2)))
    assert detail['total'] == 1000
    assert len(detail['transactions']) == 1


def test_drilldown_asset_group_net_and_month_filters():
    db = CaptureSession([FakeResult(rows=[
        transaction_row('200', flow='contribution', spending=False, visible=False, retirement=True),
        transaction_row('50', flow='employer_match', spending=False, retirement=True),
        transaction_row('-30', flow='withdrawal', spending=False, retirement=True),
        transaction_row('999', flow='contribution', spending=False),
    ])])
    detail = asyncio.run(AnnualReportService(db).get_drilldown(
        2026, 'net', month=1, asset_group='retirement', today=date(2026, 10, 2)))
    assert detail['total'] == 220
    assert len(detail['transactions']) == 3
    assert sum(t['effect'] for t in detail['transactions']) == 220
    params = db.statements[0].compile().params.values()
    assert date(2026, 1, 1) in params
    assert date(2026, 1, 31) in params
    sql = str(db.statements[0])
    assert 'is_hidden = false' in sql and 'is_transfer = false' in sql


def test_all_report_sections_expose_drilldown_buttons():
    report = AnnualReportService.summarize([
        row('-10'), row('50', investment_flow_type='contribution', include_in_spending=False),
    ], 1) | dict(year=2026, start=date(2026, 1, 1), end=date(2026, 1, 31), is_ytd=True)
    html = templates.get_template('reports/annual.html').render(
        report=report, years=[2026], request=Request({'type': 'http', 'headers': [], 'path': '/reports/annual'}))
    for text in ('category_id=food', 'account_id=account', 'asset_group=cash', 'month=1',
                 'metric=income_less_spending', '/static/js/annual-report.js'):
        assert text in html
