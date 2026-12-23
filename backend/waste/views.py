from decimal import Decimal, InvalidOperation
import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Case, F, Q, Value, When
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
import pymorphy3

from .models import (
    DropoffPoint,
    FeedbackMessage,
    PointSuggestion,
    PointSuggestionRateLimit,
    WasteItem,
    normalize_address,
)

morph = pymorphy3.MorphAnalyzer()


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
    trusted_proxies = set(getattr(settings, 'TRUSTED_PROXIES', ()) or ())

    if remote_addr and remote_addr in trusted_proxies:
        forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded_for:
            candidate_ip = forwarded_for.split(',')[0].strip()
            if candidate_ip:
                return candidate_ip

    return remote_addr or '0.0.0.0'


def _consume_rate_limit(
    ip: str,
    limit: int = 5,
    window_seconds: int = 600,
    scope: str = 'points-suggest-rate',
) -> bool:
    now = timezone.now()
    expires_at = now + timezone.timedelta(seconds=window_seconds)
    ip_key = salted_hmac(scope, ip, algorithm='sha256').hexdigest()
    PointSuggestionRateLimit.objects.get_or_create(
        pk=ip_key,
        defaults={'expires_at': expires_at},
    )

    updated = PointSuggestionRateLimit.objects.filter(
        Q(expires_at__lte=now) | Q(count__lt=limit),
        pk=ip_key,
    ).update(
        count=Case(
            When(expires_at__lte=now, then=Value(1)),
            default=F('count') + 1,
        ),
        expires_at=Case(
            When(expires_at__lte=now, then=Value(expires_at)),
            default=F('expires_at'),
        ),
    )
    return updated == 1


def _parse_coordinate(raw_value, field_name: str, min_val: float, max_val: float):
    if raw_value is None or raw_value == '':
        return None
    if isinstance(raw_value, bool):
        raise ValueError(f'{field_name} должно быть числом.')
    try:
        value = Decimal(str(raw_value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f'{field_name} должно быть числом.')
    if not value.is_finite() or value < Decimal(str(min_val)) or value > Decimal(str(max_val)):
        raise ValueError(f'{field_name} должно быть в диапазоне [{min_val}, {max_val}].')
    return value


def _validate_suggestion_payload(data: dict) -> tuple[dict, dict]:
    errors = {}

    honeypot = str(data.get('website', '') or '').strip()
    if honeypot:
        errors['spam'] = 'Обнаружен спам.'
        return {}, errors

    name = str(data.get('name', '') or '').strip()
    address = str(data.get('address', '') or '').strip()
    working_hours = str(data.get('working_hours', '') or '').strip()
    description = str(data.get('description', '') or '').strip()
    contact_email = str(data.get('contact_email', '') or '').strip()

    if len(name) < 2:
        errors['name'] = 'Название точки должно содержать минимум 2 символа.'
    elif len(name) > 300:
        errors['name'] = 'Название точки не должно превышать 300 символов.'

    if len(address) < 5:
        errors['address'] = 'Укажите более подробный адрес (минимум 5 символов).'
    elif len(address) > 300:
        errors['address'] = 'Адрес не должен превышать 300 символов.'

    if len(working_hours) > 300:
        errors['working_hours'] = 'Время работы не должно превышать 300 символов.'

    if len(description) > 1000:
        errors['description'] = 'Описание не должно превышать 1000 символов.'

    if contact_email:
        try:
            validate_email(contact_email)
        except ValidationError:
            errors['contact_email'] = 'Некорректный формат email.'

    lat = None
    lon = None
    try:
        lat = _parse_coordinate(data.get('latitude'), 'latitude', -90, 90)
    except ValueError as exc:
        errors['latitude'] = str(exc)

    try:
        lon = _parse_coordinate(data.get('longitude'), 'longitude', -180, 180)
    except ValueError as exc:
        errors['longitude'] = str(exc)

    if ('latitude' not in errors and 'longitude' not in errors) and ((lat is None) ^ (lon is None)):
        errors['coordinates'] = (
            'Укажите обе координаты (широту и долготу) или оставьте оба поля пустыми.'
        )

    accepted_type_ids = []
    raw_types = data.get('accepted_types')
    if raw_types is not None:
        if not isinstance(raw_types, list):
            errors['accepted_types'] = 'Поле accepted_types должно быть списком ID.'
        else:
            for item_id in raw_types:
                if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id <= 0:
                    errors['accepted_types'] = (
                        'Каждый элемент accepted_types должен быть положительным целым числом.'
                    )
                    break
                accepted_type_ids.append(item_id)

            if 'accepted_types' not in errors and accepted_type_ids:
                existing_ids = set(
                    WasteItem.objects.filter(id__in=accepted_type_ids).values_list('id', flat=True)
                )
                missing_ids = [item_id for item_id in accepted_type_ids if item_id not in existing_ids]
                if missing_ids:
                    errors['accepted_types'] = f'Несуществующие ID видов отходов: {missing_ids}.'

    if errors:
        return {}, errors

    cleaned = {
        'name': name,
        'address': address,
        'latitude': lat,
        'longitude': lon,
        'working_hours': working_hours,
        'description': description,
        'contact_email': contact_email,
        'accepted_type_ids': accepted_type_ids,
    }
    return cleaned, {}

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
    if not _consume_rate_limit(client_ip, limit=5, window_seconds=600, scope='points-suggest-rate'):
        return JsonResponse(
            {'error': 'Слишком много запросов. Попробуйте позже.'},
            status=429,
            json_dumps_params={'ensure_ascii': False},
        )

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse(
                {'error': 'Некорректный JSON.'},
                status=400,
                json_dumps_params={'ensure_ascii': False},
            )
        if not isinstance(payload, dict):
            return JsonResponse(
                {'error': 'Ожидается JSON-объект.'},
                status=400,
                json_dumps_params={'ensure_ascii': False},
            )
    else:
        payload = request.POST.dict()

    cleaned_data, errors = _validate_suggestion_payload(payload)
    if errors:
        return JsonResponse(
            {'errors': errors},
            status=400,
            json_dumps_params={'ensure_ascii': False},
        )

    normalized_addr = normalize_address(cleaned_data['address'])
    ten_minutes_ago = timezone.now() - timezone.timedelta(minutes=10)
    is_duplicate = PointSuggestion.objects.filter(
        ip_address=client_ip,
        normalized_address=normalized_addr,
        created_at__gte=ten_minutes_ago,
    ).exists()
    if is_duplicate:
        return JsonResponse(
            {'error': 'Предложение с таким адресом уже отправлено недавно.'},
            status=409,
            json_dumps_params={'ensure_ascii': False},
        )

    accepted_type_ids = cleaned_data.pop('accepted_type_ids')
    with transaction.atomic():
        suggestion = PointSuggestion.objects.create(
            **cleaned_data,
            normalized_address=normalized_addr,
            status=PointSuggestion.Status.PENDING,
            ip_address=client_ip,
        )
        if accepted_type_ids:
            suggestion.accepted_types.set(accepted_type_ids)

    return JsonResponse(
        {
            'id': suggestion.id,
            'status': suggestion.status,
            'message': 'Предложение отправлено на модерацию.',
        },
        status=201,
        json_dumps_params={'ensure_ascii': False},
    )


# --- SCRUM-42: валидация и защита от спама для формы обратной связи ---

def _validate_feedback_payload(data: dict) -> tuple[dict, dict]:
    """Валидация формы обратной связи + honeypot."""
    errors = {}

    # Honeypot — боты обычно заполняют скрытое поле
    if str(data.get("website", "") or "").strip():
        errors["spam"] = "Обнаружен спам."
        return {}, errors

    name = str(data.get("name", "") or "").strip()
    email = str(data.get("email", "") or "").strip()
    message = str(data.get("message", "") or "").strip()

    if len(name) < 2:
        errors["name"] = "Укажите имя (минимум 2 символа)."
    elif len(name) > 100:
        errors["name"] = "Имя не должно превышать 100 символов."

    if not message:
        errors["message"] = "Напишите сообщение."
    elif len(message) < 5:
        errors["message"] = "Сообщение слишком короткое."
    elif len(message) > 2000:
        errors["message"] = "Сообщение не должно превышать 2000 символов."

    if email:
        try:
            validate_email(email)
        except ValidationError:
            errors["email"] = "Некорректный формат email."
        if len(email) > 254:
            errors["email"] = "Email слишком длинный."

    if errors:
        return {}, errors

    return {
        "name": name,
        "email": email,
        "message": message,
    }, {}


@ensure_csrf_cookie
def feedback_create(request):
    """POST /api/feedback/ — приём сообщения обратной связи."""
    if request.method != "POST":
        return JsonResponse(
            {"error": "Method not allowed"},
            status=405,
            headers={"Allow": "POST"},
        )

    client_ip = _get_client_ip(request)

    # Rate-limit: 5 сообщений за 10 минут с одного IP (отдельный счётчик от points/suggest)
    if not _consume_rate_limit(client_ip, limit=5, window_seconds=600, scope="feedback-rate"):
        return JsonResponse(
            {"error": "Слишком много запросов. Попробуйте позже."},
            status=429,
            json_dumps_params={"ensure_ascii": False},
        )

    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse(
                {"error": "Некорректный JSON."},
                status=400,
                json_dumps_params={"ensure_ascii": False},
            )
        if not isinstance(payload, dict):
            return JsonResponse(
                {"error": "Ожидается JSON-объект."},
                status=400,
                json_dumps_params={"ensure_ascii": False},
            )
    else:
        payload = request.POST.dict()

    cleaned, errors = _validate_feedback_payload(payload)
    if errors:
        return JsonResponse(
            {"errors": errors},
            status=400,
            json_dumps_params={"ensure_ascii": False},
        )

    FeedbackMessage.objects.create(
        **cleaned,
        ip_address=client_ip,
    )

    return JsonResponse(
        {"message": "Сообщение отправлено. Спасибо!"},
        status=201,
        json_dumps_params={"ensure_ascii": False},
    )
