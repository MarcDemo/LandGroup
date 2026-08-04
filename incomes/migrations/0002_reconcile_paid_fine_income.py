from decimal import Decimal

from django.db import migrations
from django.db.models import Sum


def reconcile_paid_fine_income(apps, schema_editor):
    Fine = apps.get_model('fines', 'Fine')
    OtherIncome = apps.get_model('incomes', 'OtherIncome')

    for fine in Fine.objects.filter(approval_status='ACTIVE', amount_paid__gt=0).iterator():
        recorded = OtherIncome.objects.filter(
            source='FINE', fine_id=fine.pk
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        missing = fine.amount_paid - recorded
        if missing <= 0:
            continue
        recorder_id = fine.decided_by_id or fine.issued_by_id
        OtherIncome.objects.create(
            source='FINE',
            fine_id=fine.pk,
            amount=missing,
            description=f'Reconciled fine payment for fine #{fine.pk}',
            recorded_by_id=recorder_id,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('fines', '0003_fine_affected_week_fine_approval_status_and_more'),
        ('incomes', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(reconcile_paid_fine_income, migrations.RunPython.noop),
    ]
