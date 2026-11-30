
from prometheus_client import (
    Counter,
    Histogram,
    Gauge
)


HTTP_REQUESTS = Counter(

    "haystack_gateway_http_requests_total",

    "Total HTTP requests processed by the gateway",

    ["method", "endpoint", "status"]
)


REQUEST_DURATION = Histogram(

    "haystack_gateway_request_duration_seconds",

    "Gateway request processing duration in seconds",

    ["method", "endpoint"],

    buckets=(
        0.001,
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1.0,
        2.0,
        5.0,
        10.0,
        30.0
    )
)


REQUESTS_IN_PROGRESS = Gauge(

    "haystack_gateway_requests_in_progress",

    "Number of requests currently being processed"
)


def record_request(request, status_code, duration):

    route = request.scope.get("route")

    endpoint = getattr(
        route, "path", "unmatched"
    )

    method = request.method

    if method not in {
        "GET", "POST", "PUT",
        "DELETE", "PATCH",
        "HEAD", "OPTIONS"
    }:
        method = "OTHER"

    HTTP_REQUESTS.labels(

        method=method,

        endpoint=endpoint,

        status=str(status_code)

    ).inc()


    REQUEST_DURATION.labels(

        method=method,

        endpoint=endpoint

    ).observe(duration)
