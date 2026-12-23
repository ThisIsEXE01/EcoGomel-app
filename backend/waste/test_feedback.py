"""Тесты API формы обратной связи (SCRUM-42)."""

import json

from django.test import TestCase

from .models import FeedbackMessage, PointSuggestion, WasteItem


class FeedbackEndpointTests(TestCase):
    url = "/api/feedback/"
    ip_address = "198.51.100.25"

    def setUp(self):
        self.valid_payload = {
            "name": "Иван",
            "email": "ivan@example.com",
            "message": "Проверка работы формы обратной связи.",
        }

    def post_json(self, url=None, payload=None, ip=None):
        body = payload if isinstance(payload, str) else json.dumps(
            self.valid_payload if payload is None else payload,
            ensure_ascii=False,
        )
        return self.client.post(
            url or self.url,
            data=body,
            content_type="application/json",
            REMOTE_ADDR=ip or self.ip_address,
        )

    def test_valid_message_is_saved(self):
        response = self.post_json()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(FeedbackMessage.objects.count(), 1)

        message = FeedbackMessage.objects.get()
        self.assertEqual(message.name, "Иван")
        self.assertEqual(message.email, "ivan@example.com")
        self.assertEqual(message.message, self.valid_payload["message"])
        self.assertEqual(message.ip_address, self.ip_address)
        self.assertFalse(message.is_read)

    def test_email_is_optional(self):
        payload = {**self.valid_payload, "email": ""}

        response = self.post_json(payload=payload)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(FeedbackMessage.objects.get().email, "")

    def test_invalid_fields_are_rejected(self):
        payload = {"name": "A", "email": "not-an-email", "message": "123"}

        response = self.post_json(payload=payload)

        self.assertEqual(response.status_code, 400)
        errors = response.json()["errors"]
        self.assertIn("name", errors)
        self.assertIn("email", errors)
        self.assertIn("message", errors)
        self.assertEqual(FeedbackMessage.objects.count(), 0)

    def test_honeypot_rejects_bot_submission(self):
        payload = {**self.valid_payload, "website": "https://spam.example"}

        response = self.post_json(payload=payload)

        self.assertEqual(response.status_code, 400)
        self.assertIn("spam", response.json()["errors"])
        self.assertEqual(FeedbackMessage.objects.count(), 0)

    def test_malformed_json_is_rejected(self):
        response = self.post_json(payload='{"name":')

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_json_array_is_rejected(self):
        response = self.post_json(payload='["not", "an", "object"]')

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_only_post_is_allowed(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Allow"], "POST")

    def test_sixth_message_is_rate_limited(self):
        for _ in range(5):
            response = self.post_json()
            self.assertEqual(response.status_code, 201)

        response = self.post_json()

        self.assertEqual(response.status_code, 429)
        self.assertEqual(FeedbackMessage.objects.count(), 5)

    def test_feedback_limit_does_not_block_point_suggestion_form(self):
        for _ in range(5):
            response = self.post_json()
            self.assertEqual(response.status_code, 201)

        plastic = WasteItem.objects.create(
            name="Пластик",
            category="Пластик",
            recyclable=True,
        )
        suggestion_payload = {
            "name": "Новая точка",
            "address": "Гомель, улица Советская, 10",
            "accepted_types": [plastic.id],
        }

        response = self.post_json(
            url="/api/points/suggest/",
            payload=suggestion_payload,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(PointSuggestion.objects.count(), 1)

    def test_point_suggestion_limit_does_not_block_feedback_form(self):
        for index in range(5):
            suggestion_payload = {
                "name": f"Новая точка {index}",
                "address": f"Гомель, улица Советская, дом {index + 10}",
            }
            response = self.post_json(
                url="/api/points/suggest/",
                payload=suggestion_payload,
            )
            self.assertEqual(response.status_code, 201)

        response = self.post_json()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(FeedbackMessage.objects.count(), 1)
