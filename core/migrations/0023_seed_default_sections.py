from django.db import migrations


DEFAULT_SECTIONS = {
    "11": ("ASSH", "STEM", "BAE"),
    "12": ("SUNRISE", "SUNSET"),
}


def seed_default_sections(apps, schema_editor):
    Section = apps.get_model("core", "Section")
    for year_level, names in DEFAULT_SECTIONS.items():
        for name in names:
            Section.objects.get_or_create(year_level=year_level, name=name)


def unseed_default_sections(apps, schema_editor):
    # Keep sections that already have students; only remove empty catalog rows.
    Section = apps.get_model("core", "Section")
    for year_level, names in DEFAULT_SECTIONS.items():
        Section.objects.filter(
            year_level=year_level,
            name__in=names,
            students__isnull=True,
        ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0022_remove_studentprofile_pet_reward_seen_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_default_sections, unseed_default_sections),
    ]
