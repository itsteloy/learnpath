from django.db import migrations


def clear_all_subjects(apps, schema_editor):
    """Remove seeded/hardcoded curriculum so faculty create subjects themselves."""
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    SubjectContainer.objects.all().delete()


def noop_reverse(apps, schema_editor):
    # Seeded curriculum is intentionally not restored; faculty create subjects.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0025_change_semester_to_quarter"),
    ]

    operations = [
        migrations.RunPython(clear_all_subjects, noop_reverse),
    ]
