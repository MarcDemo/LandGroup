from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from .models import OtherIncome
from .forms import OtherIncomeForm
from django.core.paginator import Paginator
from django.db.models import Sum
from groupcore.financials import group_financial_summary

# Create your views here.

@login_required
def income_list(request):
    income_queryset = OtherIncome.objects.select_related('fine', 'recorded_by').order_by('-date_received')
    financials = group_financial_summary()
    incomes = Paginator(income_queryset, 20).get_page(request.GET.get('page'))
    return render(request, 'incomes/income_list.html', {
        'incomes': incomes,
        'total_income': financials['total_other_income'],
        'fine_income': financials['fine_income'],
        'non_fine_income': financials['non_fine_income'],
    })

@login_required
def add_income(request):
    if not request.user.is_treasurer():
        messages.error(request, "Access denied.")
        return redirect('member_dashboard')

    if request.method == 'POST':
        form = OtherIncomeForm(request.POST)
        if form.is_valid():
            income = form.save(commit=False)
            income.recorded_by = request.user
            income.save()
            messages.success(request, "Income recorded successfully.")
            return redirect('income_list')
    else:
        form = OtherIncomeForm()

    return render(request, 'incomes/add_income.html', {'form': form})
