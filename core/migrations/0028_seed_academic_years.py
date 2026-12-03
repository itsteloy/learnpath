from django.db import migrations


def seed_and_backfill_academic_years(apps, schema_editor):
    AcademicYear = apps.get_model("core", "AcademicYear")
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    Lesson = apps.get_model("core", "Lesson")
    Quiz = apps.get_model("core", "Quiz")
    InteractiveActivity = apps.get_model("core", "InteractiveActivity")

    defaults = ((2026, 2027, True), (2027, 2028, False))
    active = None
    for start, end, is_active in defaults:
        label = f"{start}-{end}"
        obj, created = AcademicYear.objects.get_or_create(
            label=label,
            defaults={
                "start_year": start,
                "end_year": end,
                "is_active": is_active,
            },
        )
        if not created and is_active and not obj.is_active:
            # Prefer keeping an existing active year if already set.
            pass
        if obj.is_active or (is_active and active is None):
            active = obj
        elif active is None:
            active = obj

    if not AcademicYear.objects.filter(is_active=True).exists() and active:
        AcademicYear.objects.filter(pk=active.pk).update(is_active=True)
        active.is_active = True

    active = AcademicYear.objects.filter(is_active=True).first() or active
    if active is None:
        return

    SubjectContainer.objects.filter(academic_year__isnull=True).update(
        academic_year_id=active.id
    )
    Lesson.objects.filter(academic_year__isnull=True).update(academic_year_id=active.id)
    Quiz.objects.filter(academic_year__isnull=True).update(academic_year_id=active.id)
    InteractiveActivity.objects.filter(academic_year__isnull=True).update(
        academic_year_id=active.id
    )


def unseed_academic_years(apps, schema_editor):
    AcademicYear = apps.get_model("core", "AcademicYear")
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    Lesson = apps.get_model("core", "Lesson")
    Quiz = apps.get_model("core", "Quiz")
    InteractiveActivity = apps.get_model("core", "InteractiveActivity")

    SubjectContainer.objects.update(academic_year=None)
    Lesson.objects.update(academic_year=None)
    Quiz.objects.update(academic_year=None)
    InteractiveActivity.objects.update(academic_year=None)
    AcademicYear.objects.filter(label__in=["2026-2027", "2027-2028"]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0027_academic_year"),
    ]

    operations = [
        migrations.RunPython(seed_and_backfill_academic_years, unseed_academic_years),
    ]
