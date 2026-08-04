from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('Assets_Expenditures', '0002_alter_asset_date_acquired_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='asset',
            name='source',
            field=models.CharField(
                choices=[('DEPOSITS', 'Weekly Savings'), ('INCOME', 'Other Income')],
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name='expenditure',
            name='source',
            field=models.CharField(
                choices=[('DEPOSITS', 'Weekly Savings'), ('INCOME', 'Other Income')],
                max_length=10,
            ),
        ),
    ]
