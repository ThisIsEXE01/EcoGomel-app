import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from waste.models import DropoffPoint, WasteItem


class CatalogSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.bottle = WasteItem.objects.create(
            name="Флаконы", category="Пластик", code="02 HDPE",
            keywords=["шампунь"], recyclable=True,
        )
        WasteItem.objects.create(name="Банка", category="Стекло", recyclable=True)

    def test_keywords_word_forms_and_combined_filters(self):
        for params in (
            {"search": "ШАМПУНЬ"},
            {"search": "шампунем hdpe", "recyclable": "true"},
            {"search": "флаконами", "category": "пЛаСтИк"},
        ):
            with self.subTest(params=params):
                response = self.client.get("/api/waste/", params)
                self.assertEqual([item["id"] for item in response.json()], [self.bottle.pk])

    def test_keyword_must_match_each_search_word(self):
        self.assertEqual(self.client.get("/api/waste/", {"search": "шампунь банка"}).json(), [])


class ImportRollbackTests(TestCase):
    def run_import(self, command, filename, records):
        with TemporaryDirectory() as directory:
            data_dir = Path(directory) / "data"
            data_dir.mkdir()
            (data_dir / filename).write_text(json.dumps(records), encoding="utf-8")
            with self.settings(BASE_DIR=Path(directory)):
                call_command(command)

    def test_missing_accepted_type_rolls_back_points_and_relations(self):
        waste = WasteItem.objects.create(name="Макулатура (бумага, картон)", recyclable=True)
        existing = DropoffPoint.objects.create(
            name="Старое название", address="Гомель", latitude=52, longitude=30,
        )
        existing.accepted_types.add(waste)
        point = dict(id=existing.pk, name="Новое название", address="Гомель", latitude=52,
                     longitude=30, working_hours="", description="", accepted_types=[])
        invalid = dict(point, id=existing.pk + 1, accepted_types=["Неизвестный тип"])
        with self.assertRaises(CommandError):
            self.run_import("import_dropoff_points", "dropoff_points.json", [point, invalid])

        existing.refresh_from_db()
        self.assertEqual(existing.name, "Старое название")
        self.assertEqual(list(existing.accepted_types.all()), [waste])
        self.assertEqual(DropoffPoint.objects.count(), 1)

    def test_incomplete_waste_record_rolls_back_catalog(self):
        valid = dict(name="Бутылка", category="Стекло", is_recyclable=True)
        with self.assertRaises(KeyError):
            self.run_import("import_waste", "waste.json", [valid, {"name": "Пакет"}])
        self.assertFalse(WasteItem.objects.exists())
