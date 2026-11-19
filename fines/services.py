from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Case, IntegerField, Sum, Value, When
from django.utils import timezone

from deposits.models import DepositSubmission, WeeklySavingsAllocation
from groupcore.models import GroupSettings, MemberProfile
from .models import Fine
from .notifications import notify_fine_activated


def period_start_for(value, settings_obj):
    elapsed = max((value - settings_obj.week_one_start).days // 7, 0)
    return settings_obj.week_one_start + timedelta(weeks=elapsed)


def deadline_for(period_start, settings_obj):
    offset = (settings_obj.weekly_deadline_weekday - period_start.weekday()) % 7
    deadline_date = period_start + timedelta(days=offset)
    naive = datetime.combine(deadline_date, settings_obj.weekly_deadline_time)
    return timezone.make_aware(naive, timezone.get_current_timezone())


def _has_qualifying_allocation(member, period_start, deadline):
    return WeeklySavingsAllocation.objects.filter(
        savings_account__member=member,
        week_start=period_start,
        amount__gt=0,
        deposit__status='APPROVED',
        deposit__date_submitted__lte=deadline,
    ).exists()


def _pending_submission_can_reach_period(member, period_start, deadline, settings_obj):
    """Defer when timely pending money can reach this period under FIFO allocation."""
    pending_total = DepositSubmission.objects.filter(
        member=member,
        status='PENDING',
        land_savings_amount__gt=0,
        date_submitted__lte=deadline,
    ).aggregate(total=Sum('land_savings_amount'))['total'] or 0
    if pending_total <= 0:
        return False

    prior_totals = dict(
        WeeklySavingsAllocation.objects.filter(
            savings_account__member=member,
            week_start__gte=settings_obj.week_one_start,
            week_start__lt=period_start,
            deposit__status='APPROVED',
        ).values_list('week_start').annotate(total=Sum('amount'))
    )
    prior_due = 0
    week = settings_obj.week_one_start
    while week < period_start:
        prior_due += max(settings_obj.weekly_contribution - prior_totals.get(week, 0), 0)
        week += timedelta(weeks=1)
    return pending_total > prior_due


def _late_allocation_exists(member, period_start, deadline):
    return WeeklySavingsAllocation.objects.filter(
        savings_account__member=member,
        week_start=period_start,
        amount__gt=0,
        deposit__status='APPROVED',
        deposit__date_submitted__gt=deadline,
    ).exists()


def _dismiss_supported_candidate(fine, deadline):
    fine.approval_status = 'DISMISSED'
    fine.decision_at = timezone.now()
    fine.decision_comment = (
        'Automatically dismissed: an approved contribution allocated to this week '
        f'was submitted by the deadline ({timezone.localtime(deadline):%d %B %Y %H:%M %Z}).'
    )
    fine.save(update_fields=['approval_status', 'decision_at', 'decision_comment'])


@transaction.atomic
def reconcile_automatic_fines(now=None):
    now = now or timezone.now()
    local_date = timezone.localtime(now).date()
    settings_obj = GroupSettings.objects.select_for_update().first()
    if not settings_obj or local_date < settings_obj.week_one_start:
        return 0

    if settings_obj.automatic_fines_start_period is None:
        settings_obj.automatic_fines_start_period = period_start_for(local_date, settings_obj)
        settings_obj.save(update_fields=['automatic_fines_start_period'])

    members = list(MemberProfile.objects.filter(is_active=True, is_superuser=False))
    period = settings_obj.automatic_fines_start_period
    created = 0
    while period <= local_date:
        deadline = deadline_for(period, settings_obj)
        if deadline >= now:
            break
        for member in members:
            if member.date_joined > deadline:
                continue
            qualifying_allocation = _has_qualifying_allocation(member, period, deadline)
            existing = Fine.objects.filter(
                member=member, origin='AUTOMATIC', affected_week=period
            ).first()
            if existing:
                if existing.approval_status == 'PENDING' and qualifying_allocation:
                    _dismiss_supported_candidate(existing, deadline)
                    continue
                if (
                    existing.approval_status == 'PENDING'
                    and existing.reason.startswith('Missed ')
                    and _late_allocation_exists(member, period, deadline)
                ):
                    existing.reason = f'Late Land Savings submission for week starting {period:%d %B %Y}'
                    existing.save(update_fields=['reason'])
                continue
            if qualifying_allocation:
                continue
            if _pending_submission_can_reach_period(member, period, deadline, settings_obj):
                continue
            late = _late_allocation_exists(member, period, deadline)
            reason = (
                f'Late Land Savings submission for week starting {period:%d %B %Y}'
                if late else
                f'Missed Land Savings deadline for week starting {period:%d %B %Y}'
            )
            _, was_created = Fine.objects.get_or_create(
                member=member,
                origin='AUTOMATIC',
                affected_week=period,
                defaults={
                    'reason': reason,
                    'amount': settings_obj.automatic_fine_amount,
                    'approval_status': 'PENDING',
                    'remarks': f'Weekly deadline: {timezone.localtime(deadline):%d %B %Y %H:%M %Z}',
                },
            )
            created += int(was_created)
        period += timedelta(weeks=1)
    return created


def ordered_for_management():
    return Fine.objects.select_related('member', 'issued_by', 'decided_by').annotate(
        management_priority=Case(
            When(approval_status='PENDING', then=Value(0)),
            When(approval_status='ACTIVE', status='UNPAID', then=Value(1)),
            When(approval_status='ACTIVE', status='PARTIAL', then=Value(2)),
            When(approval_status='ACTIVE', status='PAID', then=Value(3)),
            default=Value(4),
            output_field=IntegerField(),
        )
    ).order_by('management_priority', '-date_issued', '-id')


def attach_submission_evidence(fines, settings_obj=None):
    """Attach display-only deadline and submission evidence to fine objects."""
    settings_obj = settings_obj or GroupSettings.objects.first()
    if not settings_obj:
        return fines

    for fine in fines:
        fine.evidence_deadline = None
        fine.evidence_submission = None
        fine.evidence_note = ''
        if fine.origin != 'AUTOMATIC' or not fine.affected_week:
            continue

        deadline = deadline_for(fine.affected_week, settings_obj)
        fine.evidence_deadline = deadline
        allocation = WeeklySavingsAllocation.objects.filter(
            savings_account__member_id=fine.member_id,
            week_start=fine.affected_week,
            deposit__status='APPROVED',
        ).select_related('deposit').order_by('deposit__date_submitted', 'id').first()
        if allocation:
            fine.evidence_submission = allocation.deposit
            if allocation.deposit.date_submitted <= deadline:
                fine.evidence_note = 'This submission reached the affected week before its deadline.'
            else:
                fine.evidence_note = 'This submission reached the affected week after its deadline.'
            continue

        submission = DepositSubmission.objects.filter(
            member_id=fine.member_id,
            land_savings_amount__gt=0,
            status__in=['PENDING', 'APPROVED'],
            date_submitted__lte=deadline,
        ).order_by('-date_submitted', '-id').first()
        if submission:
            fine.evidence_submission = submission
            if submission.status == 'PENDING':
                fine.evidence_note = 'This timely submission is still awaiting review.'
            else:
                fine.evidence_note = (
                    'The most recent timely submission was applied to older arrears and did not '
                    'reach the affected week.'
                )
            continue

        late_submission = DepositSubmission.objects.filter(
            member_id=fine.member_id,
            land_savings_amount__gt=0,
            status__in=['PENDING', 'APPROVED'],
            date_submitted__gt=deadline,
            date_submitted__lte=deadline + timedelta(weeks=1),
        ).order_by('date_submitted', 'id').first()
        if late_submission:
            fine.evidence_submission = late_submission
            fine.evidence_note = 'The first related submission was recorded after the deadline.'
        else:
            fine.evidence_note = 'No Land Savings submission was recorded by the deadline.'
    return fines


@transaction.atomic
def decide_automatic_fine(fine_id, treasurer, decision, comment=''):
    if decision not in ('ACTIVE', 'DISMISSED'):
        raise ValidationError('Invalid fine decision.')
    fine = Fine.objects.select_for_update().select_related('member').get(pk=fine_id)
    if fine.origin != 'AUTOMATIC' or fine.approval_status != 'PENDING':
        raise ValidationError('This automatic fine has already been decided.')
    if decision == 'ACTIVE' and fine.affected_week:
        settings_obj = GroupSettings.objects.first()
        if settings_obj:
            deadline = deadline_for(fine.affected_week, settings_obj)
            if _has_qualifying_allocation(fine.member, fine.affected_week, deadline):
                _dismiss_supported_candidate(fine, deadline)
                return fine
            if _pending_submission_can_reach_period(
                fine.member, fine.affected_week, deadline, settings_obj
            ):
                raise ValidationError(
                    'Review the member\'s timely pending Land Savings deposit before activating this fine.'
                )
    fine.approval_status = decision
    fine.decided_by = treasurer
    fine.decision_at = timezone.now()
    fine.decision_comment = comment
    fine.save(update_fields=['approval_status', 'decided_by', 'decision_at', 'decision_comment'])
    if decision == 'ACTIVE':
        transaction.on_commit(lambda: notify_fine_activated(fine.pk), robust=True)
    return fine
