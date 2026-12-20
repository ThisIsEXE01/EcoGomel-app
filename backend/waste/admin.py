from django.contrib import admin, messages
from django.db import transaction
from django.utils.html import format_html

from .models import DropoffPoint, PointSuggestion, WasteItem


@admin.register(WasteItem)
class WasteItemAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "category", "recyclable", "map_filter_category")
    list_filter = ("recyclable", "category", "map_filter_category")
    search_fields = ("name", "code", "category")


@admin.register(DropoffPoint)
class DropoffPointAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "working_hours", "latitude", "longitude")
    search_fields = ("name", "address", "working_hours")
    filter_horizontal = ("accepted_types",)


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
        with transaction.atomic():
            for suggestion in queryset.select_for_update().select_related("created_point"):
                if suggestion.created_point_id is None:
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
                suggestion.status = PointSuggestion.Status.APPROVED
                suggestion.save(update_fields=["status", "created_point"])

        if published_count:
            self.message_user(
                request,
                f"Опубликовано точек: {published_count}.",
                level=messages.SUCCESS,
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