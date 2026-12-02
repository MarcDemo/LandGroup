from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db.models import F

from fines.models import Fine
from groupcore.models import GroupSettings, MemberProfile
from .models import DepositSubmission, SavingsAccount


class DepositSubmissionForm(forms.ModelForm):
    include_land_savings = forms.BooleanField(required=False, label='Land Savings')
    include_fine_payment = forms.BooleanField(required=False, label='Fine Payment')
    savings_weeks = forms.IntegerField(label='Savings weeks', required=False, min_value=1)
    fine_payment_amount = forms.DecimalField(required=False, min_value=Decimal('0.01'), decimal_places=2)
    selected_fines = forms.ModelMultipleChoiceField(
        queryset=Fine.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple, label='Fines to pay',
    )
    payment_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    payment_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))
    proof = forms.FileField(required=True)

    class Meta:
        model = DepositSubmission
        fields = [
            'savings_account', 'payment_date', 'payment_time', 'proof', 'remarks',
            'include_land_savings', 'savings_weeks', 'include_fine_payment',
            'fine_payment_amount', 'selected_fines',
        ]

    def _posted_list(self, name):
        if hasattr(self.data, 'getlist'):
            return self.data.getlist(name)
        value = self.data.get(name, [])
        if value in (None, ''):
            return []
        return list(value) if isinstance(value, (list, tuple)) else [str(value)]

    def __init__(self, *args, member=None, group_settings=None, hide_fine_fields_without_balance=True, **kwargs):
        super().__init__(*args, **kwargs)
        settings_obj = group_settings or GroupSettings.objects.first()
        self.weekly_rate = settings_obj.weekly_contribution if settings_obj else Decimal('0')
        if self.weekly_rate > 0:
            max_weeks = int(Decimal('99999999.99') // self.weekly_rate)
            self.fields['savings_weeks'].max_value = max_weeks
            self.fields['savings_weeks'].validators.append(MaxValueValidator(max_weeks))
        if member is None and self.data.get('member'):
            member = MemberProfile.objects.filter(pk=self.data.get('member')).first()
        self.member = member
        if member:
            self.fields['savings_account'].queryset = SavingsAccount.objects.filter(member=member, is_active=True)
            outstanding_fines = Fine.objects.active().filter(
                member=member, amount__gt=F('amount_paid'),
            ).exclude(status='PAID').order_by('date_issued', 'id')
        else:
            self.fields['savings_account'].queryset = SavingsAccount.objects.filter(
                is_active=True,
            ).select_related('member')
            outstanding_fines = Fine.objects.active().filter(
                amount__gt=F('amount_paid'),
            ).exclude(status='PAID').select_related('member').order_by('member_id', 'date_issued', 'id')

        self.fields['selected_fines'].queryset = outstanding_fines
        if member and hide_fine_fields_without_balance and not outstanding_fines.exists():
            for name in ('include_fine_payment', 'fine_payment_amount', 'selected_fines'):
                self.fields.pop(name, None)

        self.fine_rows = []
        if 'selected_fines' in self.fields:
            checked_ids = set(self._posted_list('selected_fines')) if self.is_bound else set()
            for fine in outstanding_fines:
                field_name = f'fine_allocation_{fine.pk}'
                self.fields[field_name] = forms.DecimalField(
                    required=False, min_value=Decimal('0.01'), decimal_places=2,
                    label=f'Amount for fine #{fine.pk}',
                )
                self.fine_rows.append({
                    'fine': fine,
                    'amount_field': self[field_name],
                    'checked': str(fine.pk) in checked_ids,
                })
        self.requires_fine_allocation = len(self.fine_rows) > 1

    def _clean_fine_allocations(self, data, member):
        fine_amount = data.get('fine_payment_amount') or Decimal('0')
        selected = list(data.get('selected_fines') or [])
        raw_ids = self._posted_list('selected_fines') if self.is_bound else []
        if len(raw_ids) != len(set(raw_ids)):
            self.add_error('selected_fines', 'A fine cannot be selected more than once.')

        if fine_amount and len(self.fine_rows) == 1:
            fine = self.fine_rows[0]['fine']
            if member and fine.member_id != member.id:
                self.add_error('selected_fines', 'The outstanding fine must belong to this member.')
            if fine_amount > fine.outstanding_balance:
                self.add_error(
                    'fine_payment_amount',
                    f'Amount cannot exceed the outstanding balance of UGX {fine.outstanding_balance:,.0f}.',
                )
            data['fine_allocations'] = [(fine, fine_amount)]
            return fine_amount

        if fine_amount and not selected:
            self.add_error('selected_fines', 'Select at least one fine for this payment.')

        allocations = []
        allocation_total = Decimal('0')
        for fine in selected:
            amount = data.get(f'fine_allocation_{fine.pk}')
            if not amount:
                self.add_error(f'fine_allocation_{fine.pk}', 'Enter an amount for this selected fine.')
                continue
            if member and fine.member_id != member.id:
                self.add_error('selected_fines', 'Every selected fine must belong to this member.')
            if amount > fine.outstanding_balance:
                self.add_error(
                    f'fine_allocation_{fine.pk}',
                    f'Amount cannot exceed the outstanding balance of UGX {fine.outstanding_balance:,.0f}.',
                )
            allocations.append((fine, amount))
            allocation_total += amount

        if fine_amount != allocation_total:
            self.add_error(
                'fine_payment_amount',
                f'Fine amount must equal the allocated total of UGX {allocation_total:,.0f}.',
            )
        data['fine_allocations'] = allocations
        return fine_amount

    def clean(self):
        data = super().clean()
        land = self._clean_savings(data, data.get('include_land_savings'))

        fine = Decimal('0')
        if 'fine_payment_amount' in self.fields:
            fine = data.get('fine_payment_amount') or Decimal('0')
            if data.get('include_fine_payment') != bool(fine):
                self.add_error('fine_payment_amount', 'Enter an amount when Fine Payment is selected.')
            fine = self._clean_fine_allocations(data, self.member)
        if land + fine <= 0:
            raise ValidationError('Select at least one category and enter an amount.')
        self._set_total(data, land, fine)
        return data

    def _clean_savings(self, data, selected):
        weeks = data.get('savings_weeks')
        if selected and not weeks and 'savings_weeks' not in self.errors:
            self.add_error('savings_weeks', 'Select at least one savings week.')
        if not selected or not weeks:
            return Decimal('0')
        if self.weekly_rate <= 0:
            self.add_error('savings_weeks', 'Ask the Treasurer to configure the weekly savings rate.')
            return Decimal('0')
        return weeks * self.weekly_rate

    def _set_total(self, data, land, fine):
        total = land + fine
        if total > Decimal('99999999.99'):
            raise ValidationError('The deposit total exceeds the maximum amount.')
        data['land_savings_amount'] = land
        data['calculated_total'] = total


class DirectDepositForm(DepositSubmissionForm):
    member = forms.ModelChoiceField(queryset=MemberProfile.objects.exclude(is_superuser=True))
    proof = forms.FileField(required=False)

    class Meta(DepositSubmissionForm.Meta):
        fields = [
            'member', 'savings_account', 'payment_date', 'payment_time', 'proof',
            'remarks', 'savings_weeks', 'fine_payment_amount', 'selected_fines',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, hide_fine_fields_without_balance=False, **kwargs)
        self.fields.pop('include_land_savings', None)
        self.fields.pop('include_fine_payment', None)
        self.fields['fine_payment_amount'].label = 'Fine payment amount (optional)'
        self.direct_fields = [
            self[name] for name in (
                'member', 'savings_account', 'payment_date', 'payment_time', 'proof',
                'remarks', 'savings_weeks', 'fine_payment_amount',
            )
        ]

    def clean(self):
        data = forms.ModelForm.clean(self)
        member = data.get('member')
        account = data.get('savings_account')
        land = self._clean_savings(data, bool(data.get('savings_weeks')))
        fine_amount = self._clean_fine_allocations(data, member)
        if land + fine_amount <= 0:
            raise ValidationError('Enter a Land Savings amount or a fine payment amount.')
        if account and member and account.member_id != member.id:
            self.add_error('savings_account', 'Select an account belonging to this member.')
        self._set_total(data, land, fine_amount)
        return data
