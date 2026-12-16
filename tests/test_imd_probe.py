import unittest

from scripts.imd_probe import build_headers, build_params, is_error_payload, record_count


class IMDProbeTests(unittest.TestCase):
    def test_build_headers_supports_configurable_auth(self):
        headers = build_headers("secret", "Authorization", "Bearer ", "account-user")
        self.assertEqual(headers["Authorization"], "Bearer secret")
        self.assertEqual(headers["X-User-ID"], "account-user")

    def test_station_query_uses_documented_id_parameter(self):
        self.assertEqual(build_params("current_wx", station_id="ABC"), {"id": "ABC"})

    def test_maharashtra_aws_query_uses_sid(self):
        self.assertEqual(build_params("aws_data", state_id="21"), {"sid": "21"})

    def test_district_products_use_id(self):
        self.assertEqual(build_params("districtnowcast", district_id="164"), {"id": "164"})

    def test_mapping_endpoints_do_not_invent_ids(self):
        self.assertEqual(build_params("cityforecast_mapping"), {})

    def test_error_payload_is_not_treated_as_weather_data(self):
        self.assertTrue(is_error_payload({"error": "API key missing"}))
        self.assertTrue(is_error_payload({"status": False, "message": "denied"}))
        self.assertFalse(is_error_payload({"data": [{"Temperature": "28"}]}))

    def test_record_count_handles_documented_payload_shapes(self):
        self.assertEqual(record_count([{"a": 1}, {"a": 2}]), 2)
        self.assertEqual(record_count({"data": [{"a": 1}]}), 1)
        self.assertEqual(record_count({"data": {"observed": [], "forecast": []}}), 2)
        self.assertEqual(record_count({}), 0)


if __name__ == "__main__":
    unittest.main()
