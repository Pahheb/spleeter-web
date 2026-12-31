from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0018_queue_reorder'),
    ]

    operations = [
        migrations.AddField(
            model_name='renderjob',
            name='elapsed_ms',
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='renderjob',
            name='timing',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
