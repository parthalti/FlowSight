import os
import unittest
from unittest.mock import patch
import here_traffic
from here_traffic import (
    TrafficNotConfigured, normalize_flow, normalize_incidents, traffic_snapshot
)


class HereTrafficTests(unittest.TestCase):
    def test_normalizes_flow_speed_and_geometry(self):
        result = normalize_flow({"results": [{
            "location": {"description": {"value": "Wardha Road"}, "shape": {"links": [
                {"points": [{"lat": 21.1, "lng": 79.1}, {"lat": 21.2, "lng": 79.2}]}
            ]}},
            "currentFlow": {"speed": 10, "freeFlow": 20, "jamFactor": 6.5,
                            "confidence": 0.9, "traversability": "open"}
        }]})
        self.assertEqual(result[0]["speed_kmph"], 36.0)
        self.assertEqual(result[0]["free_flow_speed_kmph"], 72.0)
        self.assertEqual(result[0]["jam_factor"], 6.5)
        self.assertEqual(result[0]["geometry"], [[21.1, 79.1], [21.2, 79.2]])

    def test_normalizes_incident_without_assuming_fields(self):
        result = normalize_incidents({"results": [{
            "location": {"description": {"value": "Sitabuldi"}},
            "incidentDetails": {"type": "accident", "severity": "major",
                                "description": {"value": "Collision reported"}}
        }]})
        self.assertEqual(result[0]["type"], "accident")
        self.assertEqual(result[0]["description"], "Collision reported")
        self.assertEqual(result[0]["geometry"], [])

    def test_missing_key_is_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(TrafficNotConfigured):
                traffic_snapshot({"lat": 21.1458, "lon": 79.0882})

    def test_rejects_bad_radius(self):
        with patch.dict(os.environ, {"HERE_API_KEY": "test-key"}):
            with self.assertRaises(ValueError):
                traffic_snapshot({"lat": 21.1458, "lon": 79.0882, "radius_m": 10000})


    def test_snapshot_fetches_both_endpoints_and_caches_without_exposing_key(self):
        flow = {"sourceUpdated": "2026-12-30T03:00:00Z", "results": [{
            "location": {"description": {"value": "Wardha Road"}, "shape": {"links": [
                {"points": [{"lat": 21.1, "lng": 79.1}, {"lat": 21.2, "lng": 79.2}]}
            ]}},
            "currentFlow": {"speed": 10, "freeFlow": 20, "jamFactor": 4, "confidence": 0.9}
        }]}
        incidents = {"results": []}
        with patch.dict(os.environ, {"HERE_API_KEY": "secret-test-key"}), patch.object(here_traffic, "_request", side_effect=[flow, incidents]) as request:
            here_traffic._cache.clear()
            here_traffic._last_request_at = 0
            first = here_traffic.traffic_snapshot({"lat": 21.1458, "lon": 79.0882})
            second = here_traffic.traffic_snapshot({"lat": 21.1458, "lon": 79.0882})
        self.assertEqual(request.call_count, 2)
        self.assertEqual(first["flow_count"], 1)
        self.assertTrue(second["cached"])
        self.assertNotIn("secret-test-key", str(first))

if __name__ == "__main__":
    unittest.main()
