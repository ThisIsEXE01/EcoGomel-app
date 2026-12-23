import re
from django.db import models


def normalize_address(address: str) -> str:
    cleaned = re.sub(r"\s+", " ", (address or "").strip())
    return cleaned.lower()


# класс для отходов
class WasteItem(models.Model):
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=200)

    code = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    recyclable = models.BooleanField()

    hazard_class = models.CharField(
        max_length=200,
        default=""
    )

    preparation_steps = models.JSONField(
        default=list
    )

    what_happens_next = models.TextField(
        default=""
    )

    keywords = models.JSONField(
        default=list
    )

    map_filter_category = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    def __str__(self):
        return self.name


# класс для пунктов приёма отходов
class DropoffPoint(models.Model):
    name = models.CharField(max_length=300)
    address = models.CharField(max_length=300)

    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6
    )

    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6
    )

    working_hours = models.CharField(max_length=300)
    description = models.TextField(default="")

    accepted_types = models.ManyToManyField(
        WasteItem,
        blank=True,
        related_name="dropoff_points"
    )

    def __str__(self):
        return self.name


# класс для предложенных новых точек приёма
class PointSuggestion(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "На модерации"
        APPROVED = "approved", "Одобрено"
        REJECTED = "rejected", "Отклонено"

    name = models.CharField(max_length=300)
    address = models.CharField(max_length=300)
    normalized_address = models.CharField(max_length=300, db_index=True, blank=True, default="")

    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True
    )

    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True
    )

    working_hours = models.CharField(max_length=300, blank=True)
    description = models.TextField(default="", blank=True)

    accepted_types = models.ManyToManyField(
        WasteItem,
        blank=True,
        related_name="point_suggestions"
    )

    contact_email = models.EmailField(blank=True)

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING
    )

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_point = models.OneToOneField(
        DropoffPoint,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_suggestion",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        self.normalized_address = normalize_address(self.address)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"


class PointSuggestionRateLimit(models.Model):
    ip_key = models.CharField(max_length=64, primary_key=True)
    count = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()


# --- SCRUM-42: форма обратной связи ---
class FeedbackMessage(models.Model):
    """Сообщения из формы обратной связи.

    Email опциональный — не храним лишние персональные данные.
    """
    name = models.CharField(max_length=100)
    email = models.EmailField(blank=True, default="")
    message = models.TextField(max_length=2000)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Сообщение обратной связи"
        verbose_name_plural = "Сообщения обратной связи"

    def __str__(self):
        return f"{self.name}: {self.message[:50]}"
