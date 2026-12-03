from django.db import migrations, models
import django.db.models.deletion


CURRICULUM = {
    ("11", "FIRST"): [
        "Oral Communication in Context",
        "Komunikasyon at Pananaliksik sa Wika at Kulturang Pilipino",
        "General Mathematics",
        "Earth and Life Science",
        "Personal Development",
        "Physical Education and Health 1",
        "Empowerment Technologies",
    ],
    ("11", "SECOND"): [
        "Reading and Writing Skills",
        "Pagbasa at Pagsusuri ng Iba't Ibang Teksto Tungo sa Pananaliksik",
        "Statistics and Probability",
        "Physical Science",
        "Understanding Culture, Society and Politics",
        "Physical Education and Health 2",
        "English for Academic and Professional Purposes",
    ],
    ("12", "FIRST"): [
        "21st Century Literature from the Philippines and the World",
        "Introduction to the Philosophy of the Human Person",
        "Physical Education and Health 3",
        "Pagsulat sa Filipino sa Piling Larangan (Akademik)",
        "Humanities Elective 1 (e.g., Creative Writing / World Religions)",
        "Social Science Elective 1 (e.g., Disciplines and Ideas in the Social Sciences)",
        "Disaster Readiness and Risk Reduction (STEM Elective)",
    ],
    ("12", "SECOND"): [
        "Contemporary Philippine Arts from the Regions",
        "Media and Information Literacy",
        "Physical Education and Health 4",
        "Applied Economics (ABM Elective)",
        "Organization and Management (ABM Elective)",
        "Humanities Elective 2 (e.g., Trends, Networks, and Critical Thinking)",
        "Inquiries, Investigations, and Immersion (Research/Work Immersion Project)",
    ],
}


def create_curriculum_subjects(apps, schema_editor):
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    for (year_level, semester), subjects in CURRICULUM.items():
        for index, name in enumerate(subjects, start=1):
            SubjectContainer.objects.get_or_create(
                year_level=year_level,
                semester=semester,
                name=name,
                defaults={"sort_order": index},
            )


def remove_curriculum_subjects(apps, schema_editor):
    SubjectContainer = apps.get_model("core", "SubjectContainer")
    for (year_level, semester), subjects in CURRICULUM.items():
        SubjectContainer.objects.filter(
            year_level=year_level,
            semester=semester,
            name__in=subjects,
        ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0012_interactiveactivity_file_quiz"),
    ]

    operations = [
        migrations.CreateModel(
            name="SubjectContainer",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "year_level",
                    models.CharField(
                        choices=[("11", "Grade 11"), ("12", "Grade 12")],
                        default="11",
                        max_length=10,
                    ),
                ),
                (
                    "semester",
                    models.CharField(
                        choices=[
                            ("FIRST", "First Semester"),
                            ("SECOND", "Second Semester"),
                        ],
                        default="FIRST",
                        max_length=10,
                    ),
                ),
                ("name", models.CharField(max_length=200)),
                ("sort_order", models.PositiveIntegerField(default=0)),
                ("is_archived", models.BooleanField(default=False)),
                (
                    "assigned_faculty",
                    models.ManyToManyField(
                        blank=True,
                        help_text="Leave empty to make this subject visible to all faculty.",
                        related_name="subject_containers",
                        to="core.facultyprofile",
                    ),
                ),
            ],
            options={
                "ordering": ["year_level", "semester", "sort_order", "name"],
                "unique_together": {("year_level", "semester", "name")},
            },
        ),
        migrations.AddField(
            model_name="lesson",
            name="subject",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="lessons",
                to="core.subjectcontainer",
            ),
        ),
        migrations.AddField(
            model_name="quiz",
            name="subject",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="quizzes",
                to="core.subjectcontainer",
            ),
        ),
        migrations.AddField(
            model_name="interactiveactivity",
            name="subject",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="activities",
                to="core.subjectcontainer",
            ),
        ),
        migrations.RunPython(create_curriculum_subjects, remove_curriculum_subjects),
    ]
