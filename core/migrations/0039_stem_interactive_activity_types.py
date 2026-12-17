from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0038_studentprofile_gender"),
    ]

    operations = [
        migrations.AddField(
            model_name="interactiveactivity",
            name="diagram_file",
            field=models.FileField(
                blank=True,
                help_text="Diagram image used by Label the Diagram activities.",
                null=True,
                upload_to="activities/diagrams/",
            ),
        ),
        migrations.AlterField(
            model_name="interactiveactivity",
            name="activity_type",
            field=models.CharField(
                choices=[
                    ("CREATIVE_WRITING", "Creative writing"),
                    ("DRAWING", "Drawing / image upload"),
                    ("FILE_QUIZ", "File quiz"),
                    ("OTHER", "Open response (text and/or file)"),
                    ("MATCHING", "Matching type"),
                    ("WORD_SCRAMBLE", "Word Scramble"),
                    ("CATEGORIZATION", "Categorization"),
                    ("SCENARIO_CHALLENGE", "Scenario Challenge"),
                    ("EQUATION_PUZZLE", "Equation Puzzle"),
                    ("NUMBER_PATTERN", "Number Pattern"),
                    ("LABEL_DIAGRAM", "Label the Diagram"),
                    ("SCIENTIFIC_CLASSIFICATION", "Scientific Classification"),
                    ("GRAPH_INTERPRETATION", "Graph Interpretation"),
                ],
                default="CREATIVE_WRITING",
                max_length=30,
            ),
        ),
    ]
