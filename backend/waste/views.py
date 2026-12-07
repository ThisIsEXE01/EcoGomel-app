from django.db.models import Q
from django.http import JsonResponse
import pymorphy3

from .models import DropoffPoint, WasteItem

morph = pymorphy3.MorphAnalyzer()


def get_word_lemmas(text: str) -> list[set[str]]:
  """Разбивает запрос на слова и собирает варианты для каждого слова."""
  words = dict.fromkeys(text.casefold().split())
  term_groups = []

  for word in words:
    clean_word = word.strip(',.!?:;()[]{}""\'')

    if not clean_word:
      continue

    clean_lower = clean_word.lower()
    variants = {clean_lower, clean_word, clean_lower.capitalize()}
    parsed = morph.parse(clean_word)

    if parsed:
        p = parsed[0]
        nf = p.normal_form.lower()
        variants.add(nf)

        for form in p.lexeme:
            fw = form.word.lower()
            variants.add(fw)
            variants.add(fw.capitalize())

    terms = {term.casefold() for term in variants if len(term) >= 2}
    if terms:
      term_groups.append(terms)

  return term_groups


def matches_search(item, groups):
  keywords = item.keywords if isinstance(item.keywords, list) else []
  fields = [item.name, item.category, item.code or '', *keywords]
  values = [value.casefold() for value in fields if isinstance(value, str)]
  return all(
      any(term in value for term in variants for value in values)
      for variants in groups
  )


def waste_to_dict(item):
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
    return JsonResponse({'error': 'Method not allowed'}, status=405, headers={'Allow': 'GET'})

  filters = Q()

  code_query = request.GET.get('code', '').strip()
  if code_query:
    filters &= Q(code__icontains=code_query)

  recyclable = request.GET.get('recyclable', '').strip()
  if recyclable.lower() in ['true', '1']:
    filters &= Q(recyclable=True)
  elif recyclable.lower() in ['false', '0']:
    filters &= Q(recyclable=False)

  # SQLite не учитывает регистр кириллицы в LIKE, а JSON хранит ключевые
  # слова с Unicode-экранированием. Сравниваем уже декодированные значения.
  category = request.GET.get('category', '').strip().casefold()
  search_query = request.GET.get('search', '').strip()
  groups = get_word_lemmas(search_query)
  if search_query and not groups and not any(char.isalnum() for char in search_query):
    return JsonResponse([], safe=False)
  queryset = WasteItem.objects.filter(filters)
  data = [
      waste_to_dict(item) for item in queryset.iterator()
      if (not category or item.category.casefold() == category)
      and (not groups or matches_search(item, groups))
  ]
  return JsonResponse(
      data, safe=False, json_dumps_params={'ensure_ascii': False}
  )


def waste_detail(request, pk):
  """GET /api/waste/<pk>/

  Получение одного отхода по ID.
  """
  if request.method != 'GET':
    return JsonResponse({'error': 'Method not allowed'}, status=405, headers={'Allow': 'GET'})

  try:
    item = WasteItem.objects.get(pk=pk)
  except WasteItem.DoesNotExist:
    return JsonResponse({'error': 'Waste item not found'}, status=404)

  return JsonResponse(
      waste_to_dict(item), json_dumps_params={'ensure_ascii': False}
  )


def point_to_dict(point):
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
    return JsonResponse({'error': 'Method not allowed'}, status=405, headers={'Allow': 'GET'})

  queryset = DropoffPoint.objects.prefetch_related('accepted_types').order_by(
      'id'
  )

  waste_id = request.GET.get('waste_id', '').strip()
  if waste_id:
    try:
      waste_id = int(waste_id)
    except ValueError:
      return JsonResponse(
          {'error': 'waste_id должен быть целым числом'},
          status=400,
          json_dumps_params={'ensure_ascii': False},
      )
    queryset = queryset.filter(accepted_types__id=waste_id)

  data = [point_to_dict(point) for point in queryset]
  return JsonResponse(
      data, safe=False, json_dumps_params={'ensure_ascii': False}
  )