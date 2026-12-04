import re

from django.db import migrations


def repair_academic_year_columns(apps, schema_editor):
    connection = schema_editor.connection
    table = "core_academicyear"
    with connection.cursor() as cursor:
        tables = connection.introspection.table_names(cursor)
        if table not in tables:
            return
        columns = {
            column.name
            for column in connection.introspection.get_table_description(cursor, table)
        }

    quote = schema_editor.quote_name
    if "start_year" not in columns:
        schema_editor.execute(
            "ALTER TABLE {} ADD COLUMN {} integer NOT NULL DEFAULT 0".format(
                quote(table), quote("start_year")
            )
        )
    if "end_year" not in columns:
        schema_editor.execute(
            "ALTER TABLE {} ADD COLUMN {} integer NOT NULL DEFAULT 0".format(
                quote(table), quote("end_year")
            )
        )

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, label FROM {} WHERE start_year = 0 OR end_year = 0".format(
                quote(table)
            )
        )
        rows = cursor.fetchall()

    for row_id, label in rows:
        match = re.fullmatch(r"\s*(\d{4})-(\d{4})\s*", label or "")
        if not match:
            continue
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE {} SET start_year = %s, end_year = %s WHERE id = %s".format(
                    quote(table)
                ),
                [int(match.group(1)), int(match.group(2)), row_id],
            )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0033_matchingsession"),
    ]

    operations = [
        migrations.RunPython(
            repair_academic_year_columns,
            migrations.RunPython.noop,
        ),
    ]
