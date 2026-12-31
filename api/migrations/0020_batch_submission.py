from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0019_render_timing')]

    operations = [
        migrations.CreateModel(
            name='BatchSubmission',
            fields=[
                ('key', models.UUIDField(editable=False, primary_key=True, serialize=False)),
                ('identity', models.CharField(max_length=64)),
                ('result', models.JSONField()),
            ],
        ),
    ]
