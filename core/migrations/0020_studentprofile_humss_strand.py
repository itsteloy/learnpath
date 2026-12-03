from django.db import migrations, models


def set_humss_strand(apps, schema_editor):
    StudentProfile = apps.get_model("core", "StudentProfile")
    StudentProfile.objects.filter(strand="GAS").update(strand="HUMSS")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0019_studentprofile_middle_name"),
    ]

    operations = [
        migrations.RunPython(set_humss_strand, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="studentprofile",
            name="strand",
            field=models.CharField(default="HUMSS", editable=False, max_length=50),
        ),
    ]
