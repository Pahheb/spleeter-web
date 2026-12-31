from django.db import migrations, models
from django.db.models import F


def backfill_rank(apps, schema_editor):
    db = schema_editor.connection.alias
    apps.get_model('api', 'RenderJob').objects.using(db).update(rank=F('sequence'))


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0017_stem_fission'),
    ]

    operations = [
        migrations.AddField(
            model_name='renderjob',
            name='rank',
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='renderqueue',
            name='revision',
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.RunPython(backfill_rank, migrations.RunPython.noop),
        migrations.AlterModelOptions(
            name='renderjob',
            options={'ordering': ['rank', 'sequence']},
        ),
    ]
