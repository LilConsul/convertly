"""docs/error-codes.md: generated, current, and where every error body's more_info points."""

import json
import re
from http import HTTPStatus

from convertly_api import error_docs
from convertly_api.export_openapi import DEFAULT_OUTPUT, ERROR_DOCS_NAME
from convertly_core.errors import ErrorCode
from convertly_core.settings import DEFAULT_ERROR_DOCS_URL

PAGE = DEFAULT_OUTPUT.parent / ERROR_DOCS_NAME
NGINX_API = (
    DEFAULT_OUTPUT.parents[1] / "src" / "nginx" / "templates" / "snippets" / "api.conf.template"
)


def test_the_committed_page_is_current():
    assert PAGE.read_text(encoding="utf-8") == error_docs.render(), "run `make api-types`"


def test_every_code_has_its_own_section_with_a_status():
    page = error_docs.render()
    headings = re.findall(r"^### (\S+)$", page, flags=re.MULTILINE)

    assert len(headings) == len(set(headings))
    assert {c.value for c in ErrorCode} <= set(headings)
    not_found = page.split("### not_found\n", 1)[1].split("###", 1)[0]
    assert "`404 Not Found`" in not_found


def test_more_info_links_to_the_code_s_section(client):
    body = client.get("/api/v1/conversions/nope").json()

    assert body["errors"][0]["more_info"] == f"{DEFAULT_ERROR_DOCS_URL}#not_found"


def test_more_info_follows_the_setting(client, settings, use_settings):
    use_settings(settings.model_copy(update={"error_docs_url": "https://docs.example/errors"}))
    response = client.get("/api/v1/batches/nope")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["errors"][0]["more_info"] == "https://docs.example/errors#not_found"


def test_nginx_429_body_is_the_error_envelope_with_the_link():
    template = NGINX_API.read_text(encoding="utf-8")
    [body] = re.findall(r"return 429 '(.*)';", template)
    rendered = body.replace("${ERROR_DOCS_URL}", DEFAULT_ERROR_DOCS_URL).replace(
        "$request_id", "r1"
    )

    error = json.loads(rendered)["errors"][0]

    assert error["code"] == "rate_limited"
    assert error["more_info"] == f"{DEFAULT_ERROR_DOCS_URL}#rate_limited"
