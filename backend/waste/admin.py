from django.contrib import admin, messages
from django.db import transaction
from .models import DropoffPoint, PointSuggestion, WasteItem


@admin.register(WasteItem)
class WasteItemAdmin(admin.ModelAdmin):
    # 1. Отображение колонок в таблице списка отходов
    list_display = ('name', 'code', 'recyclable')

    # 2. Поля, по которым работает строка поиска в админке
    search_fields = ('name', 'code', 'category')

    # 3. Фильтры справа для быстрой сортировки записей
    list_filter = ('category', 'recyclable')


@admin.register(DropoffPoint)
class DropoffPointAdmin(admin.ModelAdmin):
    # 1. Отображение колонок для точек сбора (название, адрес, график работы)
    list_display = ('name', 'address', 'working_hours')

    # 2. Поиск точек сбора по названию и адресу
    search_fields = ('name', 'address')


@admin.register(PointSuggestion)
class PointSuggestionAdmin(admin.ModelAdmin):
    # 1. Отображение предложений в списке модерации
    list_display = ('name', 'address', 'status', 'created_point', 'ip_address', 'created_at')

    # 2. Фильтрация по статусу модерации и дате создания
    list_filter = ('status', 'created_at')

    # 3. Поиск по названию, адресу, email и IP
    search_fields = ('name', 'address', 'normalized_address', 'contact_email', 'ip_address')

    # 4. Служебные поля только для чтения
    readonly_fields = ('normalized_address', 'created_point', 'ip_address', 'created_at')

    # 5. Массовые действия для модераторов
    actions = ('mark_approved', 'mark_rejected')

    @admin.action(description='Одобрить и опубликовать выбранные предложения')
    def mark_approved(self, request, queryset):
        created_count = 0
        skipped_count = 0

        with transaction.atomic():
            suggestions = list(
                queryset.select_related('created_point').prefetch_related('accepted_types')
            )
            for suggestion in suggestions:
                if suggestion.created_point_id:
                    if suggestion.status != PointSuggestion.Status.APPROVED:
                        suggestion.status = PointSuggestion.Status.APPROVED
                        suggestion.save(update_fields=['status'])
                    skipped_count += 1
                    continue

                if suggestion.latitude is None or suggestion.longitude is None:
                    self.message_user(
                        request,
                        f'Предложение #{suggestion.pk} не опубликовано: укажите координаты.',
                        level=messages.WARNING,
                    )
                    continue

                point = DropoffPoint.objects.create(
                    name=suggestion.name,
                    address=suggestion.address,
                    latitude=suggestion.latitude,
                    longitude=suggestion.longitude,
                    working_hours=suggestion.working_hours,
                    description=suggestion.description,
                )
                accepted_ids = list(suggestion.accepted_types.values_list('id', flat=True))
                if accepted_ids:
                    point.accepted_types.set(accepted_ids)

                suggestion.created_point = point
                suggestion.status = PointSuggestion.Status.APPROVED
                suggestion.save(update_fields=['created_point', 'status'])
                created_count += 1

        if created_count:
            self.message_user(request, f'Создано пунктов приёма: {created_count}.')
        if skipped_count:
            self.message_user(
                request,
                f'Пропущено уже опубликованных предложений: {skipped_count}.',
                level=messages.INFO,
            )

    @admin.action(description='Отклонить выбранные предложения')
    def mark_rejected(self, request, queryset):
        queryset.update(status=PointSuggestion.Status.REJECTED)