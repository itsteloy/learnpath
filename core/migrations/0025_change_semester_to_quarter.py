# Migration: Change from semester to quarter system
# This migration renames the semester field to quarter, preserves existing data,
# and expands the choices from 2 semesters to 4 quarters.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0024_facultyprofile_bio'),
    ]

    operations = [
        # Step 1: Drop the existing unique_together constraint on (year_level, semester, name)
        # This is needed because SQLite cannot modify the index in place
        migrations.AlterUniqueTogether(
            name='subjectcontainer',
            unique_together=set(),
        ),
        # Step 2: Add the new quarter field
        migrations.AddField(
            model_name='subjectcontainer',
            name='quarter',
            field=models.CharField(
                choices=[
                    ('FIRST', '1st Quarter'),
                    ('SECOND', '2nd Quarter'),
                    ('THIRD', '3rd Quarter'),
                    ('FOURTH', '4th Quarter'),
                ],
                default='FIRST',
                max_length=10,
            ),
        ),
        # Step 3: Copy semester values to quarter (the values FIRST and SECOND are the same)
        migrations.RunSQL(
            sql="""
                UPDATE core_subjectcontainer
                SET quarter = semester
                WHERE semester IS NOT NULL;
            """,
            reverse_sql="""
                UPDATE core_subjectcontainer
                SET semester = quarter
                WHERE quarter IS NOT NULL;
            """,
        ),
        # Step 4: Remove the old semester field
        migrations.RemoveField(
            model_name='subjectcontainer',
            name='semester',
        ),
        # Step 5: Set the new unique_together constraint on (year_level, quarter, name)
        migrations.AlterUniqueTogether(
            name='subjectcontainer',
            unique_together={('year_level', 'quarter', 'name')},
        ),
        # Step 6: Update the model ordering
        migrations.AlterModelOptions(
            name='subjectcontainer',
            options={'ordering': ['year_level', 'quarter', 'sort_order', 'name']},
        ),
    ]
