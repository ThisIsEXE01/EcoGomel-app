from django.contrib import admin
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
    list_display = ('name', 'address', 'status', 'ip_address', 'created_at')

    # 2. Фильтрация по статусу модерации и дате создания
    list_filter = ('status', 'created_at')

    # 3. Поиск по названию, адресу, email и IP
    search_fields = ('name', 'address', 'normalized_address', 'contact_email', 'ip_address')

    # 4. Служебные поля только для чтения
    readonly_fields = ('normalized_address', 'ip_address', 'created_at')

    # 5. Массовые действия для модераторов
    actions = ('mark_approved', 'mark_rejected')

    @admin.action(description='Одобрить выбранные предложения')
    def mark_approved(self, request, queryset):
        queryset.update(status=PointSuggestion.Status.APPROVED)

    @admin.action(description='Отклонить выбранные предложения')
    def mark_rejected(self, request, queryset):
        queryset.update(status=PointSuggestion.Status.REJECTED)