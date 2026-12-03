# Replace dummy STEM sections with Mater Purissima / Mater Amabilis.

from django.db import migrations

OLD_STEM_SECTIONS = {
    "11": ("NEWTON", "EINSTEIN", "GALILEO"),
    "12": ("ORION", "VEGA"),
}

NEW_STEM_SECTIONS = {
    "11": "Mater Purissima",
    "12": "Mater Amabilis",
}


def replace_stem_sections(apps, schema_editor):
    Section = apps.get_model("core", "Section")
    StudentProfile = apps.get_model("core", "StudentProfile")
    Lesson = apps.get_model("core", "Lesson")
    Quiz = apps.get_model("core", "Quiz")
    InteractiveActivity = apps.get_model("core", "InteractiveActivity")

    for year_level, new_name in NEW_STEM_SECTIONS.items():
        new_section, _ = Section.objects.get_or_create(
            strand="STEM",
            year_level=year_level,
            name=new_name,
        )
        old_names = OLD_STEM_SECTIONS.get(year_level, ())
        old_sections = list(
            Section.objects.filter(
                strand="STEM",
                year_level=year_level,
                name__in=old_names,
            )
        )
        for old in old_sections:
            StudentProfile.objects.filter(section=old).update(section=new_section)
            for lesson in Lesson.objects.filter(sections=old):
                lesson.sections.remove(old)
                lesson.sections.add(new_section)
            for quiz in Quiz.objects.filter(sections=old):
                quiz.sections.remove(old)
                quiz.sections.add(new_section)
            for activity in InteractiveActivity.objects.filter(sections=old):
                activity.sections.remove(old)
                activity.sections.add(new_section)
            # Clear M2M faculty links then delete
            if hasattr(old, "subject_teachers"):
                old.subject_teachers.clear()
            old.delete()

    # Remove any leftover STEM sections that are not the new catalog names
    keep = set(NEW_STEM_SECTIONS.values())
    Section.objects.filter(strand="STEM").exclude(name__in=keep).delete()


def restore_dummy_stem_sections(apps, schema_editor):
    Section = apps.get_model("core", "Section")
    for year_level, names in OLD_STEM_SECTIONS.items():
        for name in names:
            Section.objects.get_or_create(
                strand="STEM",
                year_level=year_level,
                name=name,
            )
    Section.objects.filter(
        strand="STEM",
        name__in=list(NEW_STEM_SECTIONS.values()),
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_strand_data_and_constraints"),
    ]

    operations = [
        migrations.RunPython(replace_stem_sections, restore_dummy_stem_sections),
    ]
