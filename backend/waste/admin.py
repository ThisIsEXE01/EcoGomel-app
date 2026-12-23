from django import forms
from django.contrib import admin, messages
from django.db import transaction
from django.utils.html import format_html

from .models import DropoffPoint, FeedbackMessage, PointSuggestion, WasteItem


class DropoffPointAdminForm(forms.ModelForm):
    class Meta:
        model = DropoffPoint
        fields = "__all__"

    def clean_latitude(self):
        latitude = self.cleaned_data.get("latitude")
        if latitude is not None and not (-90 <= latitude <= 90):
            raise forms.ValidationError("Широта должна быть в диапазоне от -90 до 90.")
        return latitude

    def clean_longitude(self):
        longitude = self.cleaned_data.get("longitude")
        if longitude is not None and not (-180 <= longitude <= 180):
            raise forms.ValidationError("Долгота должна быть в диапазоне от -180 до 180.")
        return longitude


@admin.register(WasteItem)
class WasteItemAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "recyclable", "category", "map_filter_category")
    list_filter = ("category", "recyclable", "map_filter_category")
    search_fields = ("name", "code", "category")


@admin.register(DropoffPoint)
class DropoffPointAdmin(admin.ModelAdmin):
    form = DropoffPointAdminForm
    list_display = (
        "id",
        "name",
        "address",
        "working_hours",
        "latitude",
        "longitude",
        "osm_link",
    )
    list_display_links = ("id", "name")
    search_fields = ("name", "address", "working_hours")
    filter_horizontal = ("accepted_types",)
    readonly_fields = ("osm_link",)
    fieldsets = (
        (
            "Основное",
            {"fields": ("name", "address", "working_hours", "description")},
        ),
        (
            "Координаты карты",
            {"fields": ("latitude", "longitude", "osm_link")},
        ),
        (
            "Принимаемые отходы",
            {"fields": ("accepted_types",)},
        ),
    )

    @admin.display(description="Карта")
    def osm_link(self, obj):
        if obj.pk and obj.latitude is not None and obj.longitude is not None:
            url = (
                f"https://www.openstreetmap.org/?mlat={obj.latitude}"
                f"&mlon={obj.longitude}#map=16/{obj.latitude}/{obj.longitude}"
            )
            return format_html('<a href="{}" target="_blank" rel="noopener">OSM</a>', url)
        return "—"


@admin.register(PointSuggestion)
class PointSuggestionAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "address",
        "status",
        "created_point_link",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("name", "address", "normalized_address", "contact_email")
    readonly_fields = (
        "status",
        "normalized_address",
        "created_point",
        "created_at",
    )
    actions = ("mark_approved", "mark_rejected")

    @admin.display(description="Опубликованная точка")
    def created_point_link(self, obj):
        if not obj.created_point_id:
            return "—"
        return format_html(
            '<a href="/admin/waste/dropoffpoint/{}/change/">#{}</a>',
            obj.created_point_id,
            obj.created_point_id,
        )

    @admin.action(description="Одобрить и опубликовать выбранные предложения")
    def mark_approved(self, request, queryset):
        published_count = 0
        missing_coords = []
        invalid_coords = []

        with transaction.atomic():
            suggestions = list(
                queryset.select_for_update()
                .select_related("created_point")
                .prefetch_related("accepted_types")
            )
            for suggestion in suggestions:
                if suggestion.created_point_id is None:
                    if suggestion.latitude is None or suggestion.longitude is None:
                        missing_coords.append(suggestion.pk)
                        if suggestion.status != PointSuggestion.Status.PENDING:
                            suggestion.status = PointSuggestion.Status.PENDING
                            suggestion.save(update_fields=["status"])
                        continue

                    if not (
                        -90 <= suggestion.latitude <= 90
                        and -180 <= suggestion.longitude <= 180
                    ):
                        invalid_coords.append(suggestion.pk)
                        if suggestion.status != PointSuggestion.Status.PENDING:
                            suggestion.status = PointSuggestion.Status.PENDING
                            suggestion.save(update_fields=["status"])
                        continue

                    point = DropoffPoint.objects.create(
                        name=suggestion.name,
                        address=suggestion.address,
                        latitude=suggestion.latitude,
                        longitude=suggestion.longitude,
                        working_hours=suggestion.working_hours,
                        description=suggestion.description,
                    )
                    point.accepted_types.set(suggestion.accepted_types.all())
                    suggestion.created_point = point
                    published_count += 1

                if suggestion.status != PointSuggestion.Status.APPROVED:
                    suggestion.status = PointSuggestion.Status.APPROVED
                    suggestion.save(update_fields=["status", "created_point"])
                elif suggestion.created_point_id is not None:
                    suggestion.save(update_fields=["created_point"])

        if published_count:
            self.message_user(
                request,
                f"Опубликовано точек: {published_count}.",
                level=messages.SUCCESS,
            )
        if missing_coords:
            ids = ", ".join(str(pk) for pk in missing_coords)
            self.message_user(
                request,
                (
                    "Нельзя опубликовать предложения без координат "
                    f"(latitude/longitude): {ids}. Статус оставлен pending."
                ),
                level=messages.WARNING,
            )
        if invalid_coords:
            ids = ", ".join(str(pk) for pk in invalid_coords)
            self.message_user(
                request,
                (
                    "Нельзя опубликовать предложения с некорректными координатами "
                    f"(lat -90..90, lon -180..180): {ids}. Статус оставлен pending."
                ),
                level=messages.WARNING,
            )

    @admin.action(description="Отклонить выбранные предложения")
    def mark_rejected(self, request, queryset):
        blocked = []
        rejected_count = 0

        with transaction.atomic():
            for suggestion in queryset.select_for_update():
                if suggestion.created_point_id is not None:
                    blocked.append(suggestion.pk)
                    continue
                if suggestion.status != PointSuggestion.Status.REJECTED:
                    suggestion.status = PointSuggestion.Status.REJECTED
                    suggestion.save(update_fields=["status"])
                    rejected_count += 1

        if rejected_count:
            self.message_user(
                request,
                f"Отклонено предложений: {rejected_count}.",
                level=messages.SUCCESS,
            )
        if blocked:
            ids = ", ".join(str(pk) for pk in blocked)
            self.message_user(
                request,
                f"Нельзя отклонить уже опубликованные предложения (ID: {ids}).",
                level=messages.WARNING,
            )


@admin.register(FeedbackMessage)
class FeedbackMessageAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "email", "is_read", "created_at", "short_message")
    list_filter = ("is_read", "created_at")
    search_fields = ("name", "email", "message")
    readonly_fields = ("ip_address", "created_at")
    list_editable = ("is_read",)
    ordering = ("-created_at",)

    @admin.display(description="Сообщение")
    def short_message(self, obj):
        return obj.message[:60] + ("…" if len(obj.message) > 60 else "")
