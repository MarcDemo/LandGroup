from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from fines.models import Fine
from fines.services import deadline_for
from .models import DepositSubmission, WeeklySavingsAllocation
from .utils import group_week_info


def savings_calendar(member, account, settings_obj, requested_year):
    if not settings_obj or settings_obj.weekly_contribution <= 0:
        return None
    rate = settings_obj.weekly_contribution
    start = settings_obj.week_one_start
    now = timezone.now()
    today = timezone.localtime(now).date()
    current = group_week_info(max(today, start), start)
    current_year = current['financial_year']
    allocations = defaultdict(list)
    if account:
        for row in WeeklySavingsAllocation.objects.filter(
            savings_account=account, deposit__member=member, deposit__status='APPROVED',
            week_start__gte=start,
        ).select_related('deposit').order_by('deposit__date_submitted', 'id'):
            allocations[row.week_start].append(row)

    first_year = group_week_info(start, start)['financial_year']
    last_year = group_week_info(max([today, start, *allocations]), start)['financial_year']
    years = list(range(last_year, first_year - 1, -1))
    year = next((candidate for candidate in years if str(candidate) == requested_year), current_year)
    pending = list(DepositSubmission.objects.filter(
        member=member, savings_account=account, status='PENDING', land_savings_amount__gt=0,
    ).order_by('date_submitted', 'id')) if account else []
    fines = {fine.affected_week: fine for fine in Fine.objects.active().filter(
        member=member, origin='AUTOMATIC', affected_week__isnull=False,
    )}

    weeks = []
    prior_due = Decimal('0')
    pending_total = Decimal('0')
    pending_index = 0
    period = start
    while True:
        info = group_week_info(period, start)
        if info['financial_year'] > year:
            break
        deadline = deadline_for(period, settings_obj)
        rows = allocations.get(period, ())
        paid = Decimal('0')
        completion = None
        for row in rows:
            paid += row.amount
            if completion is None and paid >= rate:
                completion = row.deposit

        while pending_index < len(pending) and pending[pending_index].date_submitted <= min(deadline, now):
            amount = pending[pending_index].land_savings_amount
            if not amount % rate:
                pending_total += amount
            pending_index += 1

        balance = max(rate - paid, Decimal('0'))
        if completion:
            status = 'Paid on time' if completion.date_submitted <= deadline else 'Paid late'
        elif member.date_joined > deadline and not rows:
            status = 'Not applicable'
        elif pending_total >= prior_due + balance:
            status = 'Pending review'
        elif now > deadline:
            status = 'Missed'
        elif period <= today:
            status = 'Due'
        else:
            status = 'Upcoming'

        if info['financial_year'] == year:
            weeks.append({
                'number': info['financial_week'], 'deadline': deadline, 'status': status,
                'is_current': period == current['period_start'] and today >= start,
                'paid': paid, 'balance': balance, 'completion': completion,
                'allocations': rows, 'fine': fines.get(period),
            })
        prior_due += balance
        period += timedelta(weeks=1)

    return {'year': year, 'years': years, 'weeks': weeks, 'rate': rate, 'account': account}
