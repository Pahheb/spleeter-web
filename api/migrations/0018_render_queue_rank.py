from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0017_stem_fission')]

    operations = [
        migrations.AddField(
            model_name='renderjob',
            name='queue_rank',
            field=models.PositiveBigIntegerField(null=True),
        ),
    ]
