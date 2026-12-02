from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from deposits.models import DepositSubmission
from fines.models import Fine
from incomes.models import OtherIncome
from Assets_Expenditures.models import Asset, Expenditure
from .models import GroupSettings, MemberProfile


class TreasurerMemberDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        GroupSettings.objects.create(week_one_start=date(2025, 7, 7), weekly_contribution=20000)
        cls.treasurer = MemberProfile.objects.create_user(username='treasury-viewer', role='TREASURER')
        cls.member = MemberProfile.objects.create_user(
            username='savings-member', first_name='Amina', last_name='Nabirye',
        )
        cls.other_member = MemberProfile.objects.create_user(username='other-saver')
        cls.deposit = DepositSubmission.objects.create(
            member=cls.member, starting_week=date(2025, 7, 7), weeks_covered=0,
            amount=20000, land_savings_amount=20000, payment_date=timezone.localdate(),
            payment_time=timezone.localtime().time(), proof='proofs/member-preview.jpg',
        )
        Fine.objects.create(member=cls.member, reason='Selected member fine', amount=5000)
        Fine.objects.create(member=cls.other_member, reason='Different member fine', amount=5000)

    def test_treasurer_can_find_member_and_open_scoped_read_only_dashboard(self):
        self.client.force_login(self.treasurer)
        directory = reverse('treasurer_member_dashboards')
        detail = reverse('treasurer_member_dashboard', args=[self.member.pk])
        self.assertContains(self.client.get(reverse('treasurer_dashboard')), directory)
        results = self.client.get(directory, {'q': 'Amina Nabirye'})
        self.assertContains(results, detail)
        self.assertNotContains(results, 'other-saver')

        response = self.client.get(detail)
        self.assertContains(response, 'Read-only member view')
        self.assertContains(response, 'Weekly Savings Calendar')
        self.assertContains(response, 'Selected member fine')
        self.assertContains(response, reverse('deposit_proof', args=[self.deposit.pk]))
        self.assertNotContains(response, 'Different member fine')
        self.assertNotContains(response, '>Make a deposit</a>')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.session['_auth_user_id'], str(self.treasurer.pk))
        self.assertEqual(self.client.post(detail).status_code, 405)
        self.assertEqual(self.client.get(reverse('treasurer_member_dashboard', args=[99999])).status_code, 404)

    def test_member_cannot_access_treasurer_directory_or_another_dashboard(self):
        self.client.force_login(self.other_member)
        self.assertEqual(self.client.get(reverse('treasurer_member_dashboards')).status_code, 403)
        detail = reverse('treasurer_member_dashboard', args=[self.member.pk])
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.assertNotContains(self.client.get(reverse('member_dashboard')), 'Selected member fine')


class MobileAppShellTests(TestCase):
    def setUp(self):
        GroupSettings.objects.create(
            week_one_start=date(2025, 7, 7), weekly_contribution=20000
        )

    def test_member_gets_mobile_deposit_and_contribution_actions(self):
        member = MemberProfile.objects.create_user(
            username='mobile-member', password='pw', role='MEMBER'
        )
        self.client.force_login(member)
        response = self.client.get(reverse('member_dashboard'))
        self.assertContains(response, 'mobile-tabbar')
        self.assertContains(response, reverse('submit_deposit'))
        self.assertContains(response, reverse('my_contributions'))
        self.assertContains(response, '>Deposit</span>', html=False)
        self.assertContains(response, 'sidebar-logout')
        self.assertContains(response, reverse('logout'))

    def test_proof_preview_has_mobile_close_controls(self):
        member = MemberProfile.objects.create_user(
            username='proof-member', password='pw', role='MEMBER'
        )
        deposit = DepositSubmission.objects.create(
            member=member,
            submitted_by=member,
            starting_week=date(2025, 7, 7),
            weeks_covered=1,
            amount=Decimal('20000'),
            land_savings_amount=Decimal('20000'),
            payment_date=timezone.localdate(),
            payment_time=timezone.localtime().time(),
        )
        deposit.proof = 'proofs/mobile-proof.jpg'
        deposit.save(update_fields=['proof'])

        self.client.force_login(member)
        response = self.client.get(reverse('member_dashboard'))

        self.assertContains(response, f'id="proofModal{deposit.id}"')
        self.assertContains(response, 'class="btn-close" data-bs-dismiss="modal"')
        self.assertContains(response, 'data-bs-dismiss="modal">Close</button>')
        self.assertContains(response, 'modal-dialog-scrollable')
        table_end = response.content.index(b'</table>')
        modal_start = response.content.index(f'id="proofModal{deposit.id}"'.encode())
        self.assertGreater(modal_start, table_end)

    def test_treasurer_gets_role_specific_mobile_actions(self):
        treasurer = MemberProfile.objects.create_user(
            username='mobile-treasurer', password='pw', role='TREASURER'
        )
        self.client.force_login(treasurer)
        response = self.client.get(reverse('treasurer_dashboard'))
        self.assertContains(response, 'mobile-tabbar')
        self.assertContains(response, reverse('manage_deposits'))
        self.assertContains(response, reverse('treasurer_reports'))
        self.assertContains(response, 'My Member Account')
        self.assertContains(response, reverse('member_dashboard'))
        self.assertContains(response, reverse('my_contributions'))
        self.assertContains(response, reverse('my_fines'))
        personal_deposit = self.client.get(reverse('submit_deposit'))
        self.assertEqual(personal_deposit.status_code, 200)

    def test_login_has_group_title_and_rotating_images(self):
        response = self.client.get(reverse('login'))
        self.assertContains(response, 'Land Investment Group')
        self.assertContains(response, 'auth-slideshow')
        self.assertContains(response, 'images/land_savings.webp')
        self.assertContains(response, 'images/jar_savings.webp')
        self.assertContains(response, 'images/jar_and_coins.webp')
        self.assertContains(response, 'https://wa.me/message/3XKDABIYDNBEH1')
        self.assertContains(response, 'Contact Deap Technologies on WhatsApp')
        self.assertContains(response, 'id="globalPageLoader"')
        self.assertContains(response, 'data-submitting')


class FinancialDashboardTests(TestCase):
    def setUp(self):
        GroupSettings.objects.create(
            week_one_start=date(2025, 7, 7), weekly_contribution=20000
        )
        self.chairman = MemberProfile.objects.create_user(
            username='chair', password='pw', role='CHAIRMAN'
        )
        self.member = MemberProfile.objects.create_user(
            username='member-finance', password='pw', role='MEMBER'
        )
        self.treasurer = MemberProfile.objects.create_user(
            username='treasurer-finance', password='pw', role='TREASURER'
        )
        DepositSubmission.objects.create(
            member=self.member,
            submitted_by=self.member,
            starting_week=date(2025, 7, 7),
            weeks_covered=1,
            amount=Decimal('100000'),
            land_savings_amount=Decimal('100000'),
            payment_date=timezone.localdate(),
            payment_time=timezone.localtime().time(),
            status='APPROVED',
        )
        fine = Fine.objects.create(
            member=self.member,
            reason='Late payment',
            amount=Decimal('50000'),
            amount_paid=Decimal('50000'),
            is_paid=True,
            status='PAID',
        )
        OtherIncome.objects.create(
            source='FINE', fine=fine, amount=Decimal('50000'),
            recorded_by=self.chairman,
        )
        Asset.objects.create(
            name='Phone', value=Decimal('20000'),
            date_acquired=timezone.localdate(), source='INCOME',
        )
        Expenditure.objects.create(
            description='Transport', amount=Decimal('10000'),
            date_spent=timezone.localdate(), source='DEPOSITS',
        )
        self.client.force_login(self.chairman)

    def test_chairman_dashboard_uses_consistent_income_and_all_outflows(self):
        response = self.client.get(reverse('chairman_dashboard'))

        self.assertEqual(response.context['total_fines'], Decimal('50000'))
        self.assertEqual(response.context['total_income'], Decimal('50000'))
        self.assertEqual(response.context['total_expenditures'], Decimal('30000'))
        self.assertEqual(response.context['available_cash'], Decimal('120000'))
        self.assertContains(response, 'My cash flow')
        self.assertContains(response, 'My Member Dashboard')
        self.assertContains(response, 'class="chairman-hero"')
        self.assertContains(response, 'class="page-loader"')

    def test_paid_fines_are_authoritative_when_income_row_is_missing(self):
        Fine.objects.create(
            member=self.member,
            reason='Paid through an older deposit',
            amount=Decimal('40000'),
            amount_paid=Decimal('40000'),
            is_paid=True,
            status='PAID',
        )

        dashboard = self.client.get(reverse('chairman_dashboard'))
        income_report = self.client.get(reverse('chairman_income_report'))

        self.assertEqual(dashboard.context['total_fines'], Decimal('90000'))
        self.assertEqual(dashboard.context['total_income'], Decimal('90000'))
        self.assertEqual(income_report.context['total_income'], Decimal('90000'))

    def test_chairman_reports_show_totals_and_asset_funding_source(self):
        assets = self.client.get(reverse('chairman_asset_report'))
        expenditures = self.client.get(reverse('chairman_expenditure_report'))
        fines = self.client.get(reverse('chairman_fine_report'))
        incomes = self.client.get(reverse('chairman_income_report'))

        self.assertContains(assets, 'Total asset value')
        self.assertContains(assets, 'Other Income')
        self.assertEqual(expenditures.context['total_outflows'], Decimal('30000'))
        self.assertEqual(fines.context['total_paid'], Decimal('50000'))
        self.assertEqual(incomes.context['total_income'], Decimal('50000'))

    def test_treasurer_pages_show_totals_and_asset_funding_source(self):
        self.client.force_login(self.treasurer)

        fines = self.client.get(reverse('manage_fines'))
        incomes = self.client.get(reverse('other_income_list'))
        assets = self.client.get(reverse('list_assets'))
        dashboard = self.client.get(reverse('treasurer_dashboard'))

        self.assertEqual(fines.context['total_paid'], Decimal('50000'))
        self.assertEqual(incomes.context['total_income'], Decimal('50000'))
        self.assertContains(assets, 'Money Used')
        self.assertContains(assets, 'Other Income')
        self.assertEqual(dashboard.context['total_outflows'], Decimal('30000'))
        self.assertEqual(dashboard.context['gross_inflows'], Decimal('150000'))
        self.assertEqual(dashboard.context['spent_from_savings'], Decimal('10000'))
        self.assertEqual(dashboard.context['spent_from_income'], Decimal('20000'))
        self.assertEqual(dashboard.context['available_deposits'], Decimal('90000'))
        self.assertEqual(dashboard.context['available_income'], Decimal('30000'))
        self.assertContains(dashboard, 'class="treasury-hero"')
        self.assertContains(dashboard, 'Cash reconciliation')
        self.assertContains(dashboard, 'Weekly Savings Account')
        self.assertContains(dashboard, 'Other Income Account')
        self.assertContains(dashboard, 'Operating expenses')

        direct_deposit = self.client.get(reverse('manage_deposits'), {'direct': '1'})
        self.assertContains(direct_deposit, 'collapse mb-4 show')
