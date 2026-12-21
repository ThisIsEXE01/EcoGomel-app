from decimal import Decimal
import json

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings

from .admin import PointSuggestionAdmin
from .models import DropoffPoint, PointSuggestion, PointSuggestionRateLimit, WasteItem


class PointsApiTests(TestCase):

    def setUp(self):
        self.pet = WasteItem.objects.create(
            name="ПЭТ-бутылки",
            category="Пластик",
            recyclable=True,
            map_filter_category="Пластик",
        )
        self.hdpe = WasteItem.objects.create(
            name="Плотный полиэтилен",
            category="Пластик",
            recyclable=True,
            map_filter_category=None,
        )
        self.battery = WasteItem.objects.create(
            name="Батарейки",
            category="Опасные отходы",
            recyclable=True,
            map_filter_category="Батарейки",
        )

        self.point = DropoffPoint.objects.create(
            name="Пункт на Барыкина",
            address="г. Гомель, ул. Барыкина, 299",
            latitude=Decimal("52.417200"),
            longitude=Decimal("30.916800"),
            working_hours="Пн-Пт 08:00-20:00",
            description="Тестовый пункт",
        )
        self.point.accepted_types.set([self.pet, self.hdpe, self.battery])

    def test_returns_empty_list_without_points(self):
        DropoffPoint.objects.all().delete()

        response = self.client.get("/api/points/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_returns_points_in_leaflet_format(self):
        response = self.client.get("/api/points/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

        data = response.json()
        self.assertEqual(len(data), 1)

        point = data[0]
        self.assertEqual(point["id"], self.point.id)
        self.assertEqual(point["name"], "Пункт на Барыкина")
        self.assertEqual(point["address"], "г. Гомель, ул. Барыкина, 299")
        self.assertEqual(point["working_hours"], "Пн-Пт 08:00-20:00")
        self.assertEqual(
            set(point),
            {
                "id",
                "name",
                "address",
                "latitude",
                "longitude",
                "working_hours",
                "description",
                "accepted_types",
            },
        )
        self.assertEqual(point["description"], "Тестовый пункт")

    def test_coordinates_are_numbers(self):
        point = self.client.get("/api/points/").json()[0]

        self.assertIsInstance(point["latitude"], float)
        self.assertIsInstance(point["longitude"], float)
        self.assertAlmostEqual(point["latitude"], 52.4172, places=4)
        self.assertAlmostEqual(point["longitude"], 30.9168, places=4)

    def test_accepted_types_are_unique_filter_categories(self):
        point = self.client.get("/api/points/").json()[0]
        self.assertEqual(point["accepted_types"], ["Батарейки", "Пластик"])

    def test_point_without_accepted_types(self):
        DropoffPoint.objects.create(
            name="Пустой пункт",
            address="г. Гомель",
            latitude=Decimal("52.430000"),
            longitude=Decimal("30.970000"),
            working_hours="Круглосуточно",
        )

        data = self.client.get("/api/points/").json()

        self.assertEqual(len(data), 2)
        self.assertEqual(data[1]["accepted_types"], [])

    def _create_other_point(self):
        other = DropoffPoint.objects.create(
            name="Пункт батареек",
            address="г. Гомель, ул. Ефремова, 11-1",
            latitude=Decimal("52.461800"),
            longitude=Decimal("30.965800"),
            working_hours="Пн-Вс 09:00-22:00",
        )
        other.accepted_types.set([self.battery])
        return other

    def test_filter_by_waste_id(self):
        other = self._create_other_point()

        data = self.client.get(f"/api/points/?waste_id={self.battery.id}").json()
        self.assertEqual({p["id"] for p in data}, {self.point.id, other.id})

        data = self.client.get(f"/api/points/?waste_id={self.pet.id}").json()
        self.assertEqual([p["id"] for p in data], [self.point.id])

    def test_filter_keeps_all_accepted_types_of_point(self):
        data = self.client.get(f"/api/points/?waste_id={self.pet.id}").json()
        self.assertEqual(data[0]["accepted_types"], ["Батарейки", "Пластик"])

    def test_filter_without_matches_returns_empty_list(self):
        response = self.client.get("/api/points/?waste_id=999999")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_filter_with_invalid_waste_id(self):
        response = self.client.get("/api/points/?waste_id=abc")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_only_get_is_allowed(self):
        response = self.client.post("/api/points/")
        self.assertEqual(response.status_code, 405)


class WasteSearchMorphologyTests(TestCase):

    def setUp(self):
        self.item1 = WasteItem.objects.create(
            name="Пластиковая бутылка",
            code="PET-01",
            category="Пластик",
            recyclable=True,
        )
        self.item2 = WasteItem.objects.create(
            name="Литиевая батарейка",
            code="BAT-02",
            category="Опасные отходы",
            recyclable=False,
        )
        self.item3 = WasteItem.objects.create(
            name="Пластиковый пакет",
            code="LDPE-02",
            category="Пластик",
            recyclable=True,
        )

    def test_search_wordforms_plural_and_singular(self):
        response = self.client.get("/api/waste/?search=бутылки")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(any(item["id"] == self.item1.id for item in data))

        response = self.client.get("/api/waste/?search=батарейки")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(any(item["id"] == self.item2.id for item in data))

    def test_multi_word_search_strict_and(self):
        response = self.client.get("/api/waste/?search=пластиковая+бутылка")
        self.assertEqual(response.status_code, 200)
        data = response.json()

        item_ids = [item["id"] for item in data]
        self.assertIn(self.item1.id, item_ids)
        self.assertNotIn(self.item3.id, item_ids)

    def test_search_by_code_intact(self):
        response = self.client.get("/api/waste/?search=PET-01")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["id"], self.item1.id)

    def test_search_by_category_intact(self):
        response = self.client.get("/api/waste/?search=Пластик")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(len(data), 1)


class PointSuggestionEndpointTests(TestCase):

    def setUp(self):
        cache.clear()
        PointSuggestionRateLimit.objects.all().delete()
        self.url = "/api/points/suggest/"
        self.plastic = WasteItem.objects.create(
            name="ПЭТ-бутылки",
            category="Пластик",
            recyclable=True,
            map_filter_category="Пластик",
        )
        self.valid_payload = {
            "name": "ЭкоТочка на Советской",
            "address": "г. Гомель, ул. Советская, 15",
            "latitude": "52.424200",
            "longitude": "31.014300",
            "working_hours": "Пн-Пт 09:00-18:00",
            "description": "Приём пластика",
            "contact_email": "user@example.com",
            "accepted_types": [self.plastic.id],
        }

    def _post_json(self, data, remote_addr="127.0.0.1", extra_headers=None):
        headers = {"REMOTE_ADDR": remote_addr}
        if extra_headers:
            headers.update(extra_headers)
        body = (
            data
            if isinstance(data, str)
            else json.dumps(data, ensure_ascii=False)
        )
        return self.client.post(
            self.url,
            data=body,
            content_type="application/json",
            **headers,
        )

    def test_anonymous_submission_with_csrf_check_enforced(self):
        csrf_client = Client(enforce_csrf_checks=True)

        forbidden = csrf_client.post(
            self.url,
            data=json.dumps(self.valid_payload, ensure_ascii=False),
            content_type="application/json",
        )
        self.assertEqual(forbidden.status_code, 403)

        csrf_response = csrf_client.get("/api/csrf/")
        self.assertEqual(csrf_response.status_code, 200)
        token = csrf_response.json()["csrfToken"]

        created = csrf_client.post(
            self.url,
            data=json.dumps(self.valid_payload, ensure_ascii=False),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["status"], PointSuggestion.Status.PENDING)

    def test_create_suggestion_success(self):
        response = self._post_json(self.valid_payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(PointSuggestion.objects.count(), 1)

        obj = PointSuggestion.objects.first()
        self.assertEqual(obj.status, PointSuggestion.Status.PENDING)
        self.assertEqual(
            obj.normalized_address, "г. гомель, ул. советская, 15"
        )
        self.assertEqual(
            list(obj.accepted_types.values_list("id", flat=True)),
            [self.plastic.id],
        )

    def test_required_fields_validation(self):
        response = self._post_json({"name": "А", "address": "123"})
        self.assertEqual(response.status_code, 400)
        errors = response.json().get("errors", {})
        self.assertIn("name", errors)
        self.assertIn("address", errors)
        self.assertEqual(PointSuggestion.objects.count(), 0)

    def test_invalid_email(self):
        payload = {**self.valid_payload, "contact_email": "not-an-email"}
        response = self._post_json(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("contact_email", response.json().get("errors", {}))

    def test_invalid_coordinates_including_nan_and_infinity(self):
        invalid_lats = [95, -95, "abc", "NaN", "Infinity", "-Infinity", True]
        for bad_lat in invalid_lats:
            cache.clear()
            PointSuggestionRateLimit.objects.all().delete()
            payload = {**self.valid_payload, "latitude": bad_lat}
            response = self._post_json(payload)
            self.assertEqual(
                response.status_code,
                400,
                f"Ожидался 400 для latitude={bad_lat!r}",
            )
            self.assertIn("latitude", response.json().get("errors", {}))

    def test_invalid_accepted_types(self):
        for bad_types in ["not-a-list", [0], [-1], [999999], [True]]:
            cache.clear()
            PointSuggestionRateLimit.objects.all().delete()
            payload = {**self.valid_payload, "accepted_types": bad_types}
            response = self._post_json(payload)
            self.assertEqual(
                response.status_code,
                400,
                f"Ожидался 400 для accepted_types={bad_types!r}",
            )
            self.assertIn("accepted_types", response.json().get("errors", {}))

    def test_honeypot_blocks_spam(self):
        payload = {**self.valid_payload, "website": "https://spam.example.com"}
        response = self._post_json(payload)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(PointSuggestion.objects.count(), 0)

    def test_duplicate_address_cyrillic_case_insensitive(self):
        first = self._post_json(self.valid_payload)
        self.assertEqual(first.status_code, 201)

        dup_payload = {
            **self.valid_payload,
            "address": "Г. ГОМЕЛЬ,   УЛ. СОВЕТСКАЯ, 15",
        }
        second = self._post_json(dup_payload)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(PointSuggestion.objects.count(), 1)

    def test_rate_limit_counts_invalid_requests_and_blocks(self):
        for _ in range(5):
            resp = self._post_json({"name": ""}, remote_addr="10.0.0.10")
            self.assertEqual(resp.status_code, 400)

        sixth = self._post_json(self.valid_payload, remote_addr="10.0.0.10")
        self.assertEqual(sixth.status_code, 429)

    @override_settings(TRUSTED_PROXIES={"127.0.0.1"})
    def test_trusted_proxy_uses_xff_and_untrusted_ignores_it(self):
        for i in range(5):
            payload = {
                **self.valid_payload,
                "address": f"г. Гомель, ул. Ленина, {i + 1}",
            }
            resp = self._post_json(
                payload,
                remote_addr="127.0.0.1",
                extra_headers={"HTTP_X_FORWARDED_FOR": "198.51.100.25, 127.0.0.1"},
            )
            self.assertEqual(resp.status_code, 201)

        limited = self._post_json(
            {**self.valid_payload, "address": "г. Гомель, ул. Ленина, 99"},
            remote_addr="127.0.0.1",
            extra_headers={"HTTP_X_FORWARDED_FOR": "198.51.100.25, 127.0.0.1"},
        )
        self.assertEqual(limited.status_code, 429)

        untrusted_fresh = self._post_json(
            {**self.valid_payload, "address": "г. Гомель, ул. Ленина, 100"},
            remote_addr="203.0.113.50",
            extra_headers={"HTTP_X_FORWARDED_FOR": "198.51.100.25"},
        )
        self.assertEqual(untrusted_fresh.status_code, 201)

        for i in range(4):
            resp = self._post_json(
                {**self.valid_payload, "address": f"г. Гомель, ул. Ленина, {200 + i}"},
                remote_addr="203.0.113.50",
                extra_headers={"HTTP_X_FORWARDED_FOR": "198.51.100.25"},
            )
            self.assertEqual(resp.status_code, 201)

        untrusted_blocked = self._post_json(
            {**self.valid_payload, "address": "г. Гомель, ул. Ленина, 299"},
            remote_addr="203.0.113.50",
            extra_headers={"HTTP_X_FORWARDED_FOR": "198.51.100.25"},
        )
        self.assertEqual(untrusted_blocked.status_code, 429)

    def test_invalid_json_returns_400(self):
        response = self._post_json("{invalid json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json().get("error"), "Некорректный JSON.")


class PointSuggestionAdminTests(TestCase):

    def setUp(self):
        self.plastic = WasteItem.objects.create(
            name="ПЭТ-бутылки",
            category="Пластик",
            recyclable=True,
            map_filter_category="Пластик",
        )
        self.suggestion = PointSuggestion.objects.create(
            name="ЭкоТочка",
            address="г. Гомель, ул. Советская, 15",
            latitude=Decimal("52.424200"),
            longitude=Decimal("31.014300"),
            working_hours="09:00-18:00",
            description="Тест",
            status=PointSuggestion.Status.PENDING,
        )
        self.suggestion.accepted_types.set([self.plastic])

        User = get_user_model()
        admin_user = User.objects.create_superuser("admin", "a@example.com", "pass12345")
        self.request = RequestFactory().post("/admin/waste/pointsuggestion/")
        self.request.user = admin_user
        self.request.session = {}
        self.request._messages = FallbackStorage(self.request)
        self.model_admin = PointSuggestionAdmin(PointSuggestion, AdminSite())

    def test_status_is_readonly_in_admin(self):
        self.assertIn("status", self.model_admin.readonly_fields)

    def test_mark_approved_creates_point_copies_types_and_is_idempotent(self):
        qs = PointSuggestion.objects.filter(pk=self.suggestion.pk)

        self.model_admin.mark_approved(self.request, qs)
        self.suggestion.refresh_from_db()

        self.assertEqual(self.suggestion.status, PointSuggestion.Status.APPROVED)
        self.assertIsNotNone(self.suggestion.created_point)
        self.assertEqual(DropoffPoint.objects.count(), 1)
        self.assertEqual(
            list(self.suggestion.created_point.accepted_types.values_list("id", flat=True)),
            [self.plastic.id],
        )

        self.model_admin.mark_approved(self.request, qs)
        self.assertEqual(DropoffPoint.objects.count(), 1)

    def test_mark_approved_skips_single_suggestion_without_coordinates(self):
        suggestion_without_coords = PointSuggestion.objects.create(
            name="Точка без координат",
            address="г. Гомель, ул. Кирова, 10",
            latitude=None,
            longitude=None,
            working_hours="09:00-18:00",
            description="Без координат",
            status=PointSuggestion.Status.PENDING,
        )
        qs = PointSuggestion.objects.filter(pk=suggestion_without_coords.pk)

        self.model_admin.mark_approved(self.request, qs)
        suggestion_without_coords.refresh_from_db()

        self.assertEqual(
            suggestion_without_coords.status,
            PointSuggestion.Status.PENDING,
        )
        self.assertIsNone(suggestion_without_coords.created_point)
        self.assertEqual(DropoffPoint.objects.count(), 0)

    def test_mark_approved_bulk_skips_missing_coords_and_publishes_valid(self):
        missing_coords = PointSuggestion.objects.create(
            name="Без координат",
            address="г. Гомель, ул. Пушкина, 1",
            latitude=None,
            longitude=Decimal("31.000000"),
            working_hours="09:00-18:00",
            description="Нет latitude",
            status=PointSuggestion.Status.PENDING,
        )
        qs = PointSuggestion.objects.filter(
            pk__in=[self.suggestion.pk, missing_coords.pk]
        )

        self.model_admin.mark_approved(self.request, qs)
        self.suggestion.refresh_from_db()
        missing_coords.refresh_from_db()

        self.assertEqual(self.suggestion.status, PointSuggestion.Status.APPROVED)
        self.assertIsNotNone(self.suggestion.created_point)
        self.assertEqual(missing_coords.status, PointSuggestion.Status.PENDING)
        self.assertIsNone(missing_coords.created_point)
        self.assertEqual(DropoffPoint.objects.count(), 1)

    def test_mark_rejected_does_not_create_point(self):
        qs = PointSuggestion.objects.filter(pk=self.suggestion.pk)

        self.model_admin.mark_rejected(self.request, qs)
        self.suggestion.refresh_from_db()

        self.assertEqual(self.suggestion.status, PointSuggestion.Status.REJECTED)
        self.assertIsNone(self.suggestion.created_point)
        self.assertEqual(DropoffPoint.objects.count(), 0)

    def test_mark_rejected_blocks_already_published_suggestion(self):
        qs = PointSuggestion.objects.filter(pk=self.suggestion.pk)

        self.model_admin.mark_approved(self.request, qs)
        self.suggestion.refresh_from_db()
        published_point_id = self.suggestion.created_point_id
        self.assertIsNotNone(published_point_id)

        self.model_admin.mark_rejected(self.request, qs)
        self.suggestion.refresh_from_db()

        self.assertEqual(self.suggestion.status, PointSuggestion.Status.APPROVED)
        self.assertEqual(self.suggestion.created_point_id, published_point_id)
        self.assertEqual(DropoffPoint.objects.count(), 1)