from django.db import migrations, models
import django.db.models.deletion
from pgvector.django import HnswIndex, VectorExtension, VectorField


class Migration(migrations.Migration):

    dependencies = [
        ("agents", "0002_chatbot_knowledge_state"),
        ("social_media_chatbot", "0001_initial"),
    ]

    operations = [
        VectorExtension(),
        migrations.CreateModel(
            name="ChatbotKnowledgeChunk",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("revision", models.PositiveIntegerField()),
                ("source_type", models.CharField(choices=[("website", "Website"), ("file", "Uploaded file")], max_length=20)),
                ("source_url", models.URLField(blank=True, max_length=2000)),
                ("source_title", models.CharField(blank=True, max_length=500)),
                ("content", models.TextField()),
                ("embedding", VectorField(dimensions=1536)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("chatbot", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="knowledge_chunks", to="agents.chatbot")),
            ],
            options={
                "indexes": [
                    models.Index(fields=["chatbot", "revision"], name="social_kchunk_bot_rev_idx"),
                    HnswIndex(fields=["embedding"], name="social_kchunk_embed_hnsw", opclasses=("vector_cosine_ops",)),
                ],
            },
        ),
    ]
