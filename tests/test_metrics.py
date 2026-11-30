
import unittest

from fastapi.testclient import TestClient

from prometheus_client.parser import (
    text_string_to_metric_families
)

from frontend.main import app


class TestGatewayMetrics(unittest.TestCase):

    def setUp(self):

        self.client = TestClient(app)

        self.client.__enter__()

        self.addCleanup(
            self.client.__exit__,
            None, None, None
        )

    def get_metric(self, name, labels):

        response = self.client.get("/metrics")

        self.assertEqual(
            response.status_code, 200
        )

        for family in text_string_to_metric_families(
            response.text
        ):

            for sample in family.samples:

                if (
                    sample.name == name
                    and sample.labels == labels
                ):

                    return sample.value

        return 0.0

    def test_metrics_endpoint(self):

        response = self.client.get("/metrics")

        self.assertEqual(
            response.status_code, 200
        )

        self.assertIn(
            "text/plain",
            response.headers["Content-Type"]
        )

        self.assertIn(
            "haystack_gateway_requests_in_progress",
            response.text
        )

    def test_request_counter(self):

        labels = {
            "method": "GET",
            "endpoint": "/livez",
            "status": "200"
        }

        before = self.get_metric(
            "haystack_gateway_http_requests_total",
            labels
        )

        response = self.client.get("/livez")

        self.assertEqual(
            response.status_code, 200
        )

        after = self.get_metric(
            "haystack_gateway_http_requests_total",
            labels
        )

        self.assertEqual(after, before + 1)

    def test_duration_histogram(self):

        labels = {
            "method": "GET",
            "endpoint": "/livez"
        }

        before = self.get_metric(
            "haystack_gateway_request_duration_seconds_count",
            labels
        )

        self.client.get("/livez")

        after = self.get_metric(
            "haystack_gateway_request_duration_seconds_count",
            labels
        )

        self.assertEqual(after, before + 1)

    def test_cardinality_protection(self):

        path = "/unknown-test-photo-12345"

        response = self.client.get(path)

        self.assertEqual(
            response.status_code, 404
        )

        metrics = self.client.get("/metrics")

        self.assertNotIn(
            f'endpoint="{path}"',
            metrics.text
        )

    def test_gauge_cleanup(self):

        before = self.get_metric(
            "haystack_gateway_requests_in_progress",
            {}
        )

        self.client.get("/livez")

        after = self.get_metric(
            "haystack_gateway_requests_in_progress",
            {}
        )

        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
