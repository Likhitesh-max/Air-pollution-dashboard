"""Unit and HTTP integration tests for AeroPulse AI dashboard."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from ai_engine import (
    analyze_air_quality,
    answer_copilot_question,
    attribute_sources,
    classify_aqi,
    compute_us_aqi_from_pm25,
    detect_anomalies,
    forecast_series,
)
from server import AeroPulseHandler, _build_fallback_telemetry


class TestAiEngine(unittest.TestCase):
    def test_aqi_classification_and_conversion(self) -> None:
        self.assertEqual(classify_aqi(30)["label"], "Good")
        self.assertEqual(classify_aqi(75)["label"], "Moderate")
        self.assertEqual(classify_aqi(175)["label"], "Unhealthy")
        self.assertGreaterEqual(compute_us_aqi_from_pm25(50.0), 100)
        self.assertLessEqual(compute_us_aqi_from_pm25(5.0), 50)

    def test_forecast_and_anomaly_detection(self) -> None:
        telemetry = _build_fallback_telemetry(28.6139, 77.2090, "New Delhi")
        # Inject an unmistakable spike into the last hour
        telemetry["hourly"]["us_aqi"][-1] = 285.0
        telemetry["hourly"]["pm2_5"][-1] = 195.0
        telemetry["current"]["us_aqi"] = 285.0
        telemetry["current"]["pm2_5"] = 195.0

        forecast = forecast_series(
            telemetry["hourly"]["time"],
            telemetry["hourly"]["us_aqi"],
            telemetry["hourly"]["pm2_5"],
            telemetry["hourly"]["wind_speed_10m"],
            horizon_hours=24,
        )
        self.assertEqual(len(forecast), 24)
        for pt in forecast:
            self.assertLessEqual(pt["aqi_p10"], pt["aqi"])
            self.assertLessEqual(pt["aqi"], pt["aqi_p90"])

        anomalies = detect_anomalies(
            telemetry["hourly"]["time"],
            telemetry["hourly"]["us_aqi"],
            telemetry["hourly"]["pm2_5"],
            telemetry["hourly"]["nitrogen_dioxide"],
        )
        self.assertGreaterEqual(len(anomalies), 1)
        self.assertIn(anomalies[0]["severity"], ("medium", "high"))

    def test_source_attribution_and_copilot(self) -> None:
        telemetry = _build_fallback_telemetry(51.5072, -0.1276, "London")
        sources = attribute_sources(telemetry["current"], hour_of_day=9)
        total = sum(s["share_pct"] for s in sources)
        self.assertAlmostEqual(total, 100.0, delta=0.5)

        analysis = analyze_air_quality(telemetry)
        self.assertIn("forecast_24h", analysis)
        self.assertIn("recommendations", analysis)

        reply = answer_copilot_question("Is it safe to run outside?", telemetry, analysis)
        self.assertIn("London", reply["answer"])


class TestHttpServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), AeroPulseHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get_json(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_endpoints(self) -> None:
        health = self._get_json("/api/health")
        self.assertEqual(health["status"], "ok")

        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertIn("AeroPulse", html)

        geo = self._get_json("/api/geocode?q=Tokyo")
        self.assertTrue(len(geo["results"]) >= 1)

        aq = self._get_json("/api/air-quality?lat=35.6762&lon=139.6503&city=Tokyo&scenario=inversion")
        self.assertEqual(aq["telemetry"]["scenario"], "inversion")
        self.assertEqual(len(aq["telemetry"]["stations"]), 7)
        self.assertEqual(len(aq["analysis"]["forecast_24h"]), 24)

        chat = self._post_json(
            "/api/ai/chat",
            {
                "question": "Summarize the 24h forecast",
                "telemetry": aq["telemetry"],
                "analysis": aq["analysis"],
            },
        )
        self.assertIn("Tokyo", chat["answer"])


if __name__ == "__main__":
    unittest.main()
