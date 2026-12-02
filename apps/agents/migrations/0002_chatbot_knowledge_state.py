from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("agents", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_filename",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_status",
            field=models.CharField(
                choices=[
                    ("queued", "Queued"),
                    ("crawling", "Crawling website"),
                    ("indexing", "Building knowledge index"),
                    ("ready", "Ready"),
                    ("failed", "Failed"),
                ],
                default="ready",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_generation",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_revision",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_request_id",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="site_crawl_job_id",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="chatbot",
            name="knowledge_error",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
