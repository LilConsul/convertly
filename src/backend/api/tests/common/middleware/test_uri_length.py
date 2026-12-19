"""A URI over 8000 bytes is a 414 with the error body."""

from convertly_api.common.middleware.uri_length import MAX_URI_BYTES


def test_a_uri_of_exactly_the_limit_is_served(client):
    path = "/api/v1/health"
    padding = MAX_URI_BYTES - len(path) - len("?x=")
    response = client.get(f"{path}?x={'a' * padding}")

    assert response.status_code == 200


def test_a_longer_uri_is_414_with_the_error_body(client):
    path = "/api/v1/health"
    padding = MAX_URI_BYTES - len(path) - len("?x=") + 1
    response = client.get(f"{path}?x={'a' * padding}", headers={"X-Request-ID": "req-414"})

    assert response.status_code == 414
    body = response.json()
    assert body["trace"] == "req-414"
    assert response.headers["x-request-id"] == "req-414"
    assert body["status_code"] == 414
    assert body["errors"][0]["code"] == "uri_too_long"
    assert body["errors"][0]["more_info"].endswith("#uri_too_long")


def test_a_long_path_is_414_before_it_is_routed(client):
    response = client.get("/api/v1/" + "a" * MAX_URI_BYTES)

    assert response.status_code == 414


def test_a_trailing_slash_is_still_fastapis_own_redirect(client):
    response = client.get("/api/v1/files/", follow_redirects=False)

    assert response.status_code == 307
