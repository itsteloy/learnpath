# Generated manually for STEM strand integration

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0028_seed_academic_years"),
    ]

    operations = [
        migrations.AddField(
            model_name="section",
            name="strand",
            field=models.CharField(
                choices=[("HUMSS", "HUMSS"), ("STEM", "STEM")],
                db_index=True,
                default="HUMSS",
                max_length=50,
            ),
        ),
        migrations.AddField(
            model_name="subjectcontainer",
            name="strand",
            field=models.CharField(
                choices=[("HUMSS", "HUMSS"), ("STEM", "STEM")],
                db_index=True,
                default="HUMSS",
                max_length=50,
            ),
        ),
        migrations.AlterField(
            model_name="studentprofile",
            name="strand",
            field=models.CharField(
                choices=[("HUMSS", "HUMSS"), ("STEM", "STEM")],
                default="HUMSS",
                max_length=50,
            ),
        ),
    ]
