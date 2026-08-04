from decimal import Decimal

from django.db.models import Sum

from Assets_Expenditures.models import Asset, Expenditure
from deposits.models import DepositSubmission
from fines.models import Fine
from incomes.models import OtherIncome


ZERO = Decimal('0')


def _sum(queryset, field):
    return queryset.aggregate(total=Sum(field))['total'] or ZERO


def group_financial_summary():
    """Return the shared cash-flow totals used by executive and treasury views."""
    approved_deposits = DepositSubmission.objects.filter(status='APPROVED')
    weekly_savings = _sum(approved_deposits, 'land_savings_amount')

    income = OtherIncome.objects.all()
    # Fine.amount_paid is the canonical payment record. Some approved fine
    # payments pre-date creation of matching OtherIncome ledger rows.
    fine_income = _sum(Fine.objects.active(), 'amount_paid')
    non_fine_income = _sum(income.exclude(source='FINE'), 'amount')
    total_other_income = fine_income + non_fine_income

    operating_expenditures = _sum(Expenditure.objects.all(), 'amount')
    asset_purchases = _sum(Asset.objects.all(), 'value')
    total_outflows = operating_expenditures + asset_purchases

    spent_from_savings = (
        _sum(Expenditure.objects.filter(source='DEPOSITS'), 'amount')
        + _sum(Asset.objects.filter(source='DEPOSITS'), 'value')
    )
    spent_from_income = (
        _sum(Expenditure.objects.filter(source='INCOME'), 'amount')
        + _sum(Asset.objects.filter(source='INCOME'), 'value')
    )
    available_savings = weekly_savings - spent_from_savings
    available_income = total_other_income - spent_from_income
    gross_inflows = weekly_savings + total_other_income

    return {
        'weekly_savings': weekly_savings,
        'fine_income': fine_income,
        'non_fine_income': non_fine_income,
        'total_other_income': total_other_income,
        'operating_expenditures': operating_expenditures,
        'asset_purchases': asset_purchases,
        'total_outflows': total_outflows,
        'gross_inflows': gross_inflows,
        'spent_from_savings': spent_from_savings,
        'spent_from_income': spent_from_income,
        'available_savings': available_savings,
        'available_income': available_income,
        'available_cash': available_savings + available_income,
    }
