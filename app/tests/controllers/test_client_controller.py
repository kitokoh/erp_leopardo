"""
Tests for ``ClientController``.

The previous version patched ``controllers.client_controller.db_manager`` — a
module that does not exist. The controller imports its data access as free
functions (``get_all_countries``, ``get_or_add_country``, ...) and opens its own
session through ``get_db_connection()``, so every test failed at import with
``ModuleNotFoundError: No module named 'views'`` and, once the import was fixed,
with ``does not have the attribute 'db_manager'``.

These tests patch the functions the controller actually calls, and assert the
contract the controller really implements:

* ``create_client`` returns the created client's details on success, and a
  ``{'success': False, 'error': ...}`` dict on validation failure;
* ``clients_crud.add_client`` is called with the session as first argument.
"""

import unittest
from unittest.mock import patch

from app.views.client_management.client_controller import ClientController

_MODULE = "app.views.client_management.client_controller"


class TestClientController(unittest.TestCase):

    def setUp(self):
        self.controller = ClientController()

    # --- Country / city helpers ------------------------------------------- #
    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_all_countries")
    def test_get_all_countries_success(self, mock_get_all_countries, mock_get_db):
        expected = [{"country_id": 1, "country_name": "Testland"}]
        mock_get_all_countries.return_value = expected

        countries = self.controller.get_all_countries()

        mock_get_all_countries.assert_called_once()
        self.assertEqual(countries, expected)
        mock_get_db.return_value.close.assert_called_once()

    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_all_countries")
    def test_get_all_countries_failure(self, mock_get_all_countries, mock_get_db):
        mock_get_all_countries.side_effect = Exception("DB error")

        countries = self.controller.get_all_countries()

        self.assertEqual(countries, [])
        # The session must still be closed on the error path.
        mock_get_db.return_value.close.assert_called_once()

    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_all_cities")
    def test_get_cities_for_country_success(self, mock_get_all_cities, mock_get_db):
        expected = [{"city_id": 1, "city_name": "Testville", "country_id": 1}]
        mock_get_all_cities.return_value = expected

        cities = self.controller.get_cities_for_country(1)

        mock_get_all_cities.assert_called_once()
        self.assertEqual(mock_get_all_cities.call_args.kwargs["country_id"], 1)
        self.assertEqual(cities, expected)

    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_or_add_country")
    def test_add_country_new(self, mock_get_or_add_country, mock_get_db):
        expected = {"country_id": 2, "country_name": "Newland"}
        mock_get_or_add_country.return_value = expected

        country_data = self.controller.add_country("Newland")

        self.assertEqual(country_data, expected)
        self.assertEqual(mock_get_or_add_country.call_args.args[1], "Newland")

    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_or_add_country")
    def test_add_country_blank_name_returns_none(self, mock_get_or_add_country, mock_get_db):
        self.assertIsNone(self.controller.add_country("   "))
        mock_get_or_add_country.assert_not_called()

    @patch(f"{_MODULE}.get_db_connection")
    @patch(f"{_MODULE}.get_or_add_city")
    def test_add_city_new(self, mock_get_or_add_city, mock_get_db):
        expected = {"city_id": 3, "city_name": "Newville", "country_id": 1}
        mock_get_or_add_city.return_value = expected

        city_data = self.controller.add_city("Newville", 1)

        self.assertEqual(city_data, expected)
        self.assertEqual(mock_get_or_add_city.call_args.args[1:], ("Newville", 1))

    # --- create_client ----------------------------------------------------- #
    @patch(f"{_MODULE}.add_activity_log")
    @patch("app.db.cruds.misc.templates_crud.get_all_templates")
    @patch("app.db.cruds.misc.status_settings_crud.get_status_setting_by_name")
    @patch(f"{_MODULE}.clients_crud")
    @patch(f"{_MODULE}.get_db_connection")
    @patch.object(ClientController, "add_city")
    @patch.object(ClientController, "add_country")
    def test_create_client_success(
        self, mock_add_country, mock_add_city, mock_get_db,
        mock_clients_crud, mock_get_status, mock_get_templates, mock_add_log,
    ):
        mock_add_country.return_value = {"country_id": 1, "country_name": "Testland"}
        mock_add_city.return_value = {"city_id": 1, "city_name": "Testville"}
        mock_get_status.return_value = {"status_id": 1, "status_name": "Client Actif"}
        mock_get_templates.return_value = [{"template_id": 7}]

        created = {
            "client_id": "test_client_id_123",
            "client_name": "Test Client Inc.",
            "success": True,
        }
        mock_clients_crud.add_client.return_value = {"success": True, "client_id": "test_client_id_123"}
        mock_clients_crud.get_client_by_id.return_value = created

        result = self.controller.create_client({
            "client_name": "Test Client Inc.",
            "company_name": "Test Solutions Ltd.",
            "primary_need_description": "Needs widgets.",
            "country_name": "Testland",
            "city_name": "Testville",
            "project_identifier": "PROJ001",
            "selected_languages": "en,fr",
            "created_by_user_id": "user_test_admin",
        })

        mock_add_country.assert_called_once_with("Testland")
        mock_add_city.assert_called_once_with("Testville", 1)

        # The session is the first positional argument of the CRUD call.
        args, _ = mock_clients_crud.add_client.call_args
        self.assertIs(args[0], mock_get_db.return_value)
        payload = args[1]
        self.assertEqual(payload["client_name"], "Test Client Inc.")
        self.assertEqual(payload["country_id"], 1)
        self.assertEqual(payload["city_id"], 1)
        self.assertEqual(payload["status_id"], 1)
        self.assertEqual(payload["languages"], "en,fr")
        self.assertEqual(payload["default_template_id"], 7)
        self.assertEqual(payload["created_by_user_id"], "user_test_admin")

        mock_clients_crud.get_client_by_id.assert_called_once_with(
            mock_get_db.return_value, "test_client_id_123"
        )
        mock_add_log.assert_called_once()
        self.assertEqual(result, created)

    @patch(f"{_MODULE}.add_activity_log")
    @patch("app.db.cruds.misc.templates_crud.get_all_templates")
    @patch("app.db.cruds.misc.status_settings_crud.get_status_setting_by_name")
    @patch(f"{_MODULE}.clients_crud")
    @patch(f"{_MODULE}.get_db_connection")
    @patch.object(ClientController, "add_city")
    @patch.object(ClientController, "add_country")
    def test_create_client_without_city(
        self, mock_add_country, mock_add_city, mock_get_db,
        mock_clients_crud, mock_get_status, mock_get_templates, mock_add_log,
    ):
        mock_add_country.return_value = {"country_id": 1, "country_name": "Testland"}
        mock_get_status.return_value = {"status_id": 1}
        mock_get_templates.return_value = []
        mock_clients_crud.add_client.return_value = {"success": True, "client_id": "c2"}
        mock_clients_crud.get_client_by_id.return_value = {"client_id": "c2", "success": True}

        self.controller.create_client({
            "client_name": "No City Client",
            "country_name": "Testland",
            "created_by_user_id": "user_test_admin",
        })

        mock_add_city.assert_not_called()
        payload = mock_clients_crud.add_client.call_args.args[1]
        self.assertIsNone(payload["city_id"])
        # No template available -> no default template.
        self.assertIsNone(payload["default_template_id"])

    @patch(f"{_MODULE}.get_db_connection")
    @patch.object(ClientController, "add_country")
    def test_create_client_fail_no_country_name(self, mock_add_country, mock_get_db):
        result = self.controller.create_client({"client_name": "Test Client C", "country_name": ""})

        self.assertFalse(result["success"])
        self.assertIn("Country name is required", result["error"])
        mock_add_country.assert_not_called()

    @patch("app.db.cruds.misc.templates_crud.get_all_templates")
    @patch("app.db.cruds.misc.status_settings_crud.get_status_setting_by_name")
    @patch(f"{_MODULE}.clients_crud")
    @patch(f"{_MODULE}.get_db_connection")
    @patch.object(ClientController, "add_country")
    def test_create_client_fail_no_client_name(
        self, mock_add_country, mock_get_db, mock_clients_crud, mock_get_status, mock_get_templates
    ):
        mock_add_country.return_value = {"country_id": 1, "country_name": "SomeCountry"}
        mock_get_status.return_value = {"status_id": 1}
        mock_get_templates.return_value = []

        result = self.controller.create_client({"client_name": "", "country_name": "SomeCountry"})

        mock_add_country.assert_called_once_with("SomeCountry")
        mock_clients_crud.add_client.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("error", result)

    @patch("app.db.cruds.misc.templates_crud.get_all_templates")
    @patch("app.db.cruds.misc.status_settings_crud.get_status_setting_by_name")
    @patch(f"{_MODULE}.clients_crud")
    @patch(f"{_MODULE}.get_db_connection")
    @patch.object(ClientController, "add_country")
    def test_create_client_crud_failure_is_reported(
        self, mock_add_country, mock_get_db, mock_clients_crud, mock_get_status, mock_get_templates
    ):
        mock_add_country.return_value = {"country_id": 1, "country_name": "Testland"}
        mock_get_status.return_value = {"status_id": 1}
        mock_get_templates.return_value = []
        mock_clients_crud.add_client.return_value = {"success": False, "error": "duplicate identifier"}

        result = self.controller.create_client({
            "client_name": "Dup Client",
            "country_name": "Testland",
            "created_by_user_id": "user_test_admin",
        })

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "duplicate identifier")


if __name__ == "__main__":
    unittest.main()
