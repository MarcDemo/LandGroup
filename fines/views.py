from django.shortcuts import render, redirect, get_object_or_404
from .models import Fine
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Prefetch, Sum
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseNotAllowed
from deposits.views import _export
from django.contrib import messages
from django.utils import timezone
from .forms import FineForm
from .services import (
    attach_submission_evidence, decide_automatic_fine, ordered_for_management,
    reconcile_automatic_fines,
)
from incomes.models import OtherIncome
from deposits.models import FinePaymentAllocation

# Create your views here.
@login_required
def my_fines(request):
    approved_allocations = FinePaymentAllocation.objects.filter(
        deposit__status='APPROVED',
    ).select_related('deposit__reviewed_by')
    fines = Fine.objects.active().filter(member=request.user).prefetch_related(
        Prefetch('payment_allocations', queryset=approved_allocations, to_attr='approved_allocations'),
    ).order_by('-date_issued')
    total_fines = fines.aggregate(Sum('amount'))['amount__sum'] or 0
    outstanding_total = sum((fine.outstanding_balance for fine in fines), 0)
    fines = Paginator(fines, 20).get_page(request.GET.get('page'))
    attach_submission_evidence(fines)
    return render(request, 'fines/my_fines.html', {
        'fines': fines,
        'total_fines': total_fines,
        'outstanding_total': outstanding_total,
    })

@login_required
def manage_fines(request):
    if not request.user.is_treasurer():
        messages.error(request, "Access denied.")
        return redirect('member_dashboard')

    reconcile_automatic_fines()
    fines_queryset = ordered_for_management()
    active_fines = Fine.objects.active()
    total_assessed = active_fines.aggregate(total=Sum('amount'))['total'] or 0
    total_paid = active_fines.aggregate(total=Sum('amount_paid'))['total'] or 0
    fines = Paginator(fines_queryset, 20).get_page(request.GET.get('page'))
    attach_submission_evidence(fines)
    return render(request, 'fines/manage_fines.html', {
        'fines': fines,
        'total_assessed': total_assessed,
        'total_paid': total_paid,
        'total_outstanding': total_assessed - total_paid,
    })


@login_required
def add_fine(request):
    if not request.user.is_treasurer():
        messages.error(request, "Access denied.")
        return redirect('member_dashboard')

    if request.method == 'POST':
        form = FineForm(request.POST)
        if form.is_valid():
            fine = form.save(commit=False)
            fine.issued_by = request.user
            fine.save()
            messages.success(request, f"Fine added for {fine.member.username}.")
            return redirect('manage_fines')
    else:
        form = FineForm()

    return render(request, 'fines/add_fine.html', {'form': form})


@login_required
@transaction.atomic
def mark_fine_paid(request, fine_id):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not request.user.is_treasurer():
        messages.error(request, "Access denied.")
        return redirect('member_dashboard')

    fine = get_object_or_404(Fine.objects.active().select_for_update(), id=fine_id)
    fine.is_paid = True
    fine.amount_paid = fine.amount
    fine.status = 'PAID'
    fine.save(update_fields=['is_paid', 'amount_paid', 'status'])
    recorded_amount = OtherIncome.objects.filter(fine=fine, source='FINE').aggregate(
        total=Sum('amount'))['total'] or 0
    missing_income = fine.amount - recorded_amount
    if missing_income > 0:
        OtherIncome.objects.create(
            source='FINE',
            fine=fine,
            amount=missing_income,
            description=f"Fine payment from {fine.member.get_full_name() or fine.member.username}",
            recorded_by=request.user
        )

    messages.success(request, f"Marked fine for {fine.member.username} as paid.")
    return redirect('manage_fines')


@login_required
def download_my_fines(request, format):
    approved_allocations = FinePaymentAllocation.objects.filter(
        deposit__status='APPROVED',
    ).select_related('deposit__reviewed_by')
    fines = Fine.objects.active().filter(member=request.user).prefetch_related(
        Prefetch('payment_allocations', queryset=approved_allocations, to_attr='approved_allocations'),
    ).order_by('-date_issued')
    attach_submission_evidence(fines)
    headers = ['Fine date', 'Description', 'Original amount', 'Amount paid', 'Balance', 'Status', 'Affected week', 'Deadline', 'Submission reference', 'Submitted at', 'Evidence', 'Related transactions', 'Approved by', 'Approval date']
    rows = []
    for fine in fines:
        allocations = fine.approved_allocations
        evidence = fine.evidence_submission
        rows.append([fine.date_issued, fine.reason, fine.amount, fine.amount_paid, fine.outstanding_balance, fine.get_status_display(),
                     fine.affected_week or '-',
                     timezone.localtime(fine.evidence_deadline).strftime('%Y-%m-%d %H:%M %Z') if fine.evidence_deadline else '-',
                     evidence.transaction_reference if evidence else '-',
                     timezone.localtime(evidence.date_submitted).strftime('%Y-%m-%d %H:%M %Z') if evidence else '-',
                     fine.evidence_note or '-',
                     ', '.join(a.deposit.transaction_reference or f'Deposit #{a.deposit_id}' for a in allocations) or '-',
                     ', '.join((a.deposit.reviewed_by.get_full_name() or a.deposit.reviewed_by.username) for a in allocations if a.deposit.reviewed_by) or '-',
                     ', '.join(timezone.localtime(a.deposit.date_reviewed).strftime('%Y-%m-%d %H:%M %Z') for a in allocations if a.deposit.date_reviewed) or '-'])
    return _export(format, f'{request.user.username}-fines', 'My Fine Transaction History', headers, rows)


def _decide_fine(request, fine_id, decision):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not request.user.is_treasurer():
        messages.error(request, 'Access denied.')
        return redirect('member_dashboard')
    try:
        fine = decide_automatic_fine(
            fine_id, request.user, decision, request.POST.get('comment', '').strip()
        )
        verb = 'activated' if fine.approval_status == 'ACTIVE' else 'dismissed'
        messages.success(request, f'Fine for {fine.member.username} {verb}.')
    except (Fine.DoesNotExist, ValidationError) as exc:
        messages.error(request, str(exc))
    return redirect('manage_fines')


@login_required
def activate_fine(request, fine_id):
    return _decide_fine(request, fine_id, 'ACTIVE')


@login_required
def dismiss_fine(request, fine_id):
    return _decide_fine(request, fine_id, 'DISMISSED')
