from datetime import timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
import pymorphy3

from .models import DropoffPoint, PointSuggestion, PointSuggestionRateLimit, WasteItem

morph = pymorphy3.MorphAnalyzer()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RATE_LIMIT_MAX_REQUESTS = 5
RATE_LIMIT_WINDOW_SECONDS = 600


def get_word_lemmas(text: str) -> list[set[str]]:
    """Разбивает запрос на слова и собирает варианты (исходное, лемму и словоформы)."""
    words = dict.fromkeys(text.strip().split())
    term_groups = []

    for word in words:
        clean_word = word.strip(',.!?:;()[]{}""\'')
        if not clean_word:
            continue

        clean_lower = clean_word.casefold()
        variants = {clean_lower, clean_word, clean_lower.capitalize()}

        parsed = morph.parse(clean_word)
        if parsed:
            p = parsed[0]
            variants.add(p.normal_form.casefold())
            for form in p.lexeme:
                fw = form.word.casefold()
                variants.add(fw)
                variants.add(fw.capitalize())

        terms = {term.casefold() for term in variants if len(term) >= 2}
        if terms:
            term_groups.append(terms)

    return term_groups


def matches_search(item: WasteItem, word_groups: list[set[str]]) -> bool:
    """Проверяет, что для каждой группы слов (AND) есть совпадение хотя бы по одному варианту (OR)."""
    haystacks = [
        (item.name or '').casefold(),
        (item.category or '').casefold(),
        (item.code or '').casefold(),
        ' '.join(str(k) for k in (item.keywords or [])).casefold(),
    ]

    for variants in word_groups:
        if not any(term in hay for term in variants for hay in haystacks):
            return False
    return True


def waste_to_dict(item: WasteItem) -> dict:
    """Превращает объект отхода из базы данных в формат JSON."""
    return {
        'id': item.id,
        'name': item.name,
        'category': item.category,
        'code': item.code,
        'recyclable': item.recyclable,
        'hazard_class': item.hazard_class,
        'preparation_steps': item.preparation_steps,
        'what_happens_next': item.what_happens_next,
        'keywords': item.keywords,
        'map_filter_category': item.map_filter_category,
    }


def waste_list(request):
    """GET /api/waste/

    GET /api/waste/?search=PET&code=01&category=Пластик&recyclable=true

    Получение списка отходов с морфологическим поиском и фильтрацией.
    """
    if request.method != 'GET':
        return JsonResponse(
            {'error': 'Method not allowed'},
            status=405,
            headers={'Allow': 'GET'},
        )

    filters = Q()

    code_query = request.GET.get('code', '').strip()
    if code_query:
        filters &= Q(code__icontains=code_query)

    recyclable = request.GET.get('recyclable', '').strip().lower()
    if recyclable in {'true', '1'}:
        filters &= Q(recyclable=True)
    elif recyclable in {'false', '0'}:
        filters &= Q(recyclable=False)

    category = request.GET.get('category', '').strip()
    category_folded = category.casefold()

    search_query = request.GET.get('search', '').strip()
    groups = get_word_lemmas(search_query) if search_query else []

    if search_query and not groups and not any(ch.isalnum() for ch in search_query):
        return JsonResponse([], safe=False)

    queryset = WasteItem.objects.filter(filters).order_by('id')
    data = [
        waste_to_dict(item)
        for item in queryset.iterator()
        if (not category_folded or (item.category or '').casefold() == category_folded)
        and (not groups or matches_search(item, groups))
    ]

    return JsonResponse(
        data,
        safe=False,
        json_dumps_params={'ensure_ascii': False},
    )


def waste_detail(request, pk):
    """GET /api/waste/<pk>/

    Получение одного отхода по ID.
    """
    if request.method != 'GET':
        return JsonResponse(
            {'error': 'Method not allowed'},
            status=405,
            headers={'Allow': 'GET'},
        )

    try:
        item = WasteItem.objects.get(pk=pk)
    except WasteItem.DoesNotExist:
        return JsonResponse({'error': 'Waste item not found'}, status=404)

    return JsonResponse(
        waste_to_dict(item),
        json_dumps_params={'ensure_ascii': False},
    )


def point_to_dict(point: DropoffPoint) -> dict:
    """Превращает пункт приёма в формат JSON для карты Leaflet."""
    accepted_types = sorted({
        waste.map_filter_category or waste.category
        for waste in point.accepted_types.all()
    })

    return {
        'id': point.id,
        'name': point.name,
        'address': point.address,
        'latitude': float(point.latitude),
        'longitude': float(point.longitude),
        'working_hours': point.working_hours,
        'description': point.description,
        'accepted_types': accepted_types,
    }


def points_list(request):
    """GET /api/points/

    GET /api/points/?waste_id=1

    Список пунктов приёма для карты.
    """
    if request.method != 'GET':
        return JsonResponse(
            {'error': 'Method not allowed'},
            status=405,
            headers={'Allow': 'GET'},
        )

    queryset = DropoffPoint.objects.prefetch_related('accepted_types').order_by('id')

    waste_id = request.GET.get('waste_id', '').strip()
    if waste_id:
        try:
            waste_id_int = int(waste_id)
        except ValueError:
            return JsonResponse(
                {'error': 'waste_id должен быть целым числом'},
                status=400,
                json_dumps_params={'ensure_ascii': False},
            )
        queryset = queryset.filter(accepted_types__id=waste_id_int)

    data = [point_to_dict(point) for point in queryset]
    return JsonResponse(
        data,
        safe=False,
        json_dumps_params={'ensure_ascii': False},
    )


def csrf_token_view(request):
    """GET /api/csrf/ — выдаёт CSRF-токен для анонимных POST-запросов."""
    if request.method != 'GET':
        return JsonResponse(
            {'error': 'Method not allowed'},
            status=405,
            headers={'Allow': 'GET'},
        )
    token = get_token(request)
    return JsonResponse({'csrfToken': token})


def _get_client_ip(request) -> str:
    remote_addr = (request.META.get('REMOTE_ADDR') or '').strip()
    trusted_proxies = set(getattr(settings, 'TRUSTED_PROXIES', set()) or set())

    if remote_addr and remote_addr in trusted_proxies:
        xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if xff:
            parts = [part.strip() for part in xff.split(',') if part.strip()]
            for candidate in reversed(parts):
                if candidate not in trusted_proxies:
                    return candidate
            if parts:
                return parts[0]

    return remote_addr or 'unknown'


def _rate_limit_ip_key(client_ip: str) -> str:
    """Формирует ключ для PointSuggestionRateLimit.ip_key с учётом ограничений длины поля."""
    if hasattr(PointSuggestionRateLimit, 'build_ip_key'):
        return PointSuggestionRateLimit.build_ip_key(client_ip)
    digest = hashlib.sha256(f"{settings.SECRET_KEY}:{client_ip}".encode('utf-8')).hexdigest()
    return digest


def _check_and_increment_rate_limit(client_ip: str) -> bool:
    """Возвращает True, если лимит не превышен; False — если нужно вернуть 429."""
    now = timezone.now()
    expires_at = now + timezone.timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS)
    ip_key = _rate_limit_ip_key(client_ip)

    with transaction.atomic():
        record = (
            PointSuggestionRateLimit.objects.select_for_update()
            .filter(ip_key=ip_key)
            .first()
        )
        if record is None:
            PointSuggestionRateLimit.objects.create(
                ip_key=ip_key,
                count=1,
                expires_at=expires_at,
            )
            return True

        if record.expires_at <= now:
            record.count = 1
            record.expires_at = expires_at
            record.save(update_fields=['count', 'expires_at'])
            return True

        if record.count >= RATE_LIMIT_MAX_REQUESTS:
            return False

        record.count += 1
        record.save(update_fields=['count'])
        return True


def _parse_coordinate(value, field_name: str, min_val: float, max_val: float):
    if value is None or value == '':
        return None, None
    if isinstance(value, bool):
        return None, f'{field_name} должно быть числом.'

    try:
        num = float(value)
    except (TypeError, ValueError):
        return None, f'{field_name} должно быть числом.'

    if not math.isfinite(num) or num < min_val or num > max_val:
        return None, f'{field_name} должно быть в диапазоне [{min_val}, {max_val}].'

    try:
        dec = Decimal(str(value).strip())
    except InvalidOperation:
        return None, f'{field_name} имеет некорректный формат.'

    return dec, None


@ensure_csrf_cookie
def points_suggest(request):
    """POST /api/points/suggest/ — приём предложения нового пункта."""
    if request.method != 'POST':
        return JsonResponse(
            {'error': 'Method not allowed'},
            status=405,
            headers={'Allow': 'POST'},
        )

    client_ip = _get_client_ip(request)
    if not _check_and_increment_rate_limit(client_ip):
        return JsonResponse(
            {'error': 'Слишком много запросов. Попробуйте позже.'},
            status=429,
            json_dumps_params={'ensure_ascii': False},
        )

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse(
            {'error': 'Некорректный JSON.'},
            status=400,
            json_dumps_params={'ensure_ascii': False},
        )

    if not isinstance(payload, dict):
        return JsonResponse(
            {'error': 'Некорректный JSON.'},
            status=400,
            json_dumps_params={'ensure_ascii': False},
        )

    if payload.get('website'):
        return JsonResponse(
            {'errors': {'website': ['Spam detected.']}},
            status=400,
            json_dumps_params={'ensure_ascii': False},
        )

    errors = {}

    name = str(payload.get('name') or '').strip()
    if len(name) < 2:
        errors['name'] = ['Укажите название пункта (минимум 2 символа).']

    address = str(payload.get('address') or '').strip()
    if len(address) < 5:
        errors['address'] = ['Укажите адрес пункта (минимум 5 символов).']

    contact_email = str(payload.get('contact_email') or '').strip()
    if contact_email and not EMAIL_RE.match(contact_email):
        errors['contact_email'] = ['Некорректный email.']

    latitude, lat_err = _parse_coordinate(payload.get('latitude'), 'latitude', -90.0, 90.0)
    if lat_err:
        errors['latitude'] = [lat_err]

    longitude, lon_err = _parse_coordinate(payload.get('longitude'), 'longitude', -180.0, 180.0)
    if lon_err:
        errors['longitude'] = [lon_err]

    accepted_types_raw = payload.get('accepted_types', [])
    waste_items = []
    if accepted_types_raw is not None:
        if not isinstance(accepted_types_raw, list):
            errors['accepted_types'] = ['accepted_types должен быть списком ID.']
        else:
            valid_ids = []
            invalid_item = False
            for raw_id in accepted_types_raw:
                if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
                    invalid_item = True
                    break
                valid_ids.append(raw_id)
            if invalid_item:
                errors['accepted_types'] = ['Некорректный ID вида отходов.']
            elif valid_ids:
                found_items = list(WasteItem.objects.filter(pk__in=valid_ids))
                if len(found_items) != len(set(valid_ids)):
                    errors['accepted_types'] = ['Один или несколько видов отходов не найдены.']
                else:
                    waste_items = found_items

    if errors:
        return JsonResponse(
            {'errors': errors},
            status=400,
            json_dumps_params={'ensure_ascii': False},
        )

    normalized_address = ' '.join(address.casefold().split())
    ten_minutes_ago = timezone.now() - timedelta(minutes=10)
    if PointSuggestion.objects.filter(
        normalized_address=normalized_address,
        ip_address=client_ip,
        created_at__gte=ten_minutes_ago,
    ).exists():
        return JsonResponse(
            {'error': 'Предложение с таким адресом уже существует.'},
            status=409,
            json_dumps_params={'ensure_ascii': False},
        )

    with transaction.atomic():
        suggestion = PointSuggestion.objects.create(
            name=name,
            address=address,
            normalized_address=normalized_address,
        ip_address=client_ip,
        latitude=latitude,
            longitude=longitude,
            working_hours=str(payload.get('working_hours') or '').strip(),
            description=str(payload.get('description') or '').strip(),
            contact_email=contact_email,
            status=PointSuggestion.Status.PENDING,
        )
        if waste_items:
            suggestion.accepted_types.set(waste_items)

    return JsonResponse(
        {'id': suggestion.id, 'status': suggestion.status},
        status=201,
        json_dumps_params={'ensure_ascii': False},
    )


