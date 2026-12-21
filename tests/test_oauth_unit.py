"""OAuth 纯逻辑单测：PKCE、scope 解析与客户端校验（不连库）。"""

from __future__ import annotations

import pytest

from core import oauth

pytestmark = pytest.mark.unit


def test_pkce_s256_matches_rfc7636_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert oauth.pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_scope_text_parsing_is_space_and_comma_tolerant():
    assert oauth.parse_scope_text("") == []
    assert oauth.parse_scope_text("docs.read docs.text") == ["docs.read", "docs.text"]
    assert oauth.parse_scope_text("docs.text,docs.read docs.text") == [
        "docs.read", "docs.text",
    ]
    with pytest.raises(oauth.OAuthError) as exc:
        oauth.parse_scope_text("docs.read docs.write")
    assert exc.value.error == "invalid_scope"
    assert oauth.scope_text(["docs.read", "docs.text"]) == "docs.read docs.text"


def test_effective_scopes_intersects_client_allow_list():
    class DummyClient:
        allowed_scopes = "docs.read,docs.text"

    assert oauth.effective_scopes(DummyClient(), ["docs.text", "docs.read"]) == [
        "docs.read", "docs.text",
    ]
    assert oauth.effective_scopes(DummyClient(), ["rundowns.read"]) == []
