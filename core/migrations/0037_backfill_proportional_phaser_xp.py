from django.db import migrations


PHASER_ACTIVITY_TYPES = (
    "WORD_SCRAMBLE",
    "CATEGORIZATION",
    "SCENARIO_CHALLENGE",
)
STUDENT_XP_MAX = 10000


def award_proportional_xp(apps, schema_editor):
    database = schema_editor.connection.alias
    ActivitySubmission = apps.get_model("core", "ActivitySubmission")
    StudentProfile = apps.get_model("core", "StudentProfile")
    submissions = (
        ActivitySubmission.objects.using(database)
        .filter(
            activity__activity_type__in=PHASER_ACTIVITY_TYPES,
            xp_awarded=0,
            score__gt=0,
            max_score__gt=0,
        )
        .select_related("activity")
        .order_by("pk")
    )

    for submission in submissions.iterator():
        reward = max(int(submission.activity.xp_reward or 0), 0)
        xp_earned = int(
            reward * (submission.score / max(submission.max_score, 1))
        )
        if xp_earned <= 0:
            continue

        student = StudentProfile.objects.using(database).get(
            pk=submission.student_id
        )
        student.xp = (student.xp or 0) + xp_earned
        student.level = student.xp // STUDENT_XP_MAX + 1
        student.save(update_fields=["xp", "level"])

        submission.xp_awarded = xp_earned
        submission.save(update_fields=["xp_awarded"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0036_alter_interactiveactivity_activity_type_and_more"),
    ]

    operations = [
        migrations.RunPython(award_proportional_xp, migrations.RunPython.noop),
    ]
