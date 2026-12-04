from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0032_activitysubmission_answers_json_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="MatchingSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("started_at", models.DateTimeField(auto_now_add=True)),
                ("ends_at", models.DateTimeField()),
                ("lives_remaining", models.PositiveIntegerField(default=5)),
                ("status", models.CharField(choices=[("ACTIVE", "Active"), ("COMPLETED", "Completed"), ("EXPIRED", "Expired"), ("FAILED", "Out of lives")], default="ACTIVE", max_length=12)),
                ("attempt_number", models.PositiveIntegerField(default=1)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("activity", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="matching_sessions", to="core.interactiveactivity")),
                ("submission", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="matching_session", to="core.activitysubmission")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="matching_sessions", to="core.studentprofile")),
            ],
            options={
                "ordering": ["-started_at"],
            },
        ),
    ]
