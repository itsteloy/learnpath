# Data migration: backfill HUMSS, rename G11 STEM -> STEM (SET), seed STEM sections,
# then apply strand-aware unique constraints.

from django.db import migrations, models


def backfill_and_seed_strands(apps, schema_editor):
    Section = apps.get_model("core", "Section")
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    StudentProfile = apps.get_model("core", "StudentProfile")

    Section.objects.filter(strand__isnull=True).update(strand="HUMSS")
    Section.objects.filter(strand="").update(strand="HUMSS")
    SubjectContainer.objects.filter(strand__isnull=True).update(strand="HUMSS")
    SubjectContainer.objects.filter(strand="").update(strand="HUMSS")
    StudentProfile.objects.exclude(strand__in=["HUMSS", "STEM"]).update(strand="HUMSS")

    # Rename colliding HUMSS Grade 11 section "STEM" -> "STEM (SET)"
    Section.objects.filter(year_level="11", name="STEM").update(
        name="STEM (SET)", strand="HUMSS"
    )

    defaults = {
        "HUMSS": {
            "11": ("ASSH", "STEM (SET)", "BAE"),
            "12": ("SUNRISE", "SUNSET"),
        },
        "STEM": {
            "11": ("NEWTON", "EINSTEIN", "GALILEO"),
            "12": ("ORION", "VEGA"),
        },
    }
    for strand, by_year in defaults.items():
        for year_level, names in by_year.items():
            for name in names:
                Section.objects.get_or_create(
                    strand=strand,
                    year_level=year_level,
                    name=name,
                )


def reverse_strand_data(apps, schema_editor):
    Section = apps.get_model("core", "Section")
    Section.objects.filter(year_level="11", name="STEM (SET)", strand="HUMSS").update(
        name="STEM"
    )
    Section.objects.filter(strand="STEM").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0029_strand_fields"),
    ]

    operations = [
        migrations.RunPython(backfill_and_seed_strands, reverse_strand_data),
        migrations.AlterUniqueTogether(
            name="section",
            unique_together={("strand", "year_level", "name")},
        ),
        migrations.AlterUniqueTogether(
            name="subjectcontainer",
            unique_together={
                ("academic_year", "strand", "year_level", "quarter", "name")
            },
        ),
        migrations.AlterModelOptions(
            name="section",
            options={"ordering": ["strand", "year_level", "name"]},
        ),
        migrations.AlterModelOptions(
            name="subjectcontainer",
            options={
                "ordering": [
                    "academic_year",
                    "strand",
                    "year_level",
                    "quarter",
                    "sort_order",
                    "name",
                ]
            },
        ),
    ]
