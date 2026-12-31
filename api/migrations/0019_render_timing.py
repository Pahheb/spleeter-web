from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0018_render_queue_rank')]

    operations = [
        migrations.AddField(
            model_name='renderjob', name='active_ms', field=models.PositiveBigIntegerField(null=True),
        ),
        migrations.AddField(
            model_name='renderjob', name='timing', field=models.JSONField(default=dict),
        ),
    ]
