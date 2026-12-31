"""OAuth 纯逻辑单测：PKCE、scope 解析与客户端/凭据校验（不连库）。"""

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


def test_redirect_uri_validation_restricts_scheme_and_fragment():
    from core.oauth import normalize_redirect_uris

    assert normalize_redirect_uris(
        ["http://localhost/cb", "https://example.com/oauth?x=1"]
    ) == ["http://localhost/cb", "https://example.com/oauth?x=1"]
    assert normalize_redirect_uris("http://localhost/cb\n\n http://localhost/cb ") == [
        "http://localhost/cb"
    ]
    for bad in (
        "ftp://example.com/cb",
        "javascript://alert(1)",
        "http://localhost/cb#frag",
        "http://user:pass@localhost/cb",
        "http://localhost/cb x",
    ):
        with pytest.raises(ValueError):
            normalize_redirect_uris([bad])


def test_redirect_uri_requires_https_for_remote_hosts_when_enabled():
    from django.test import override_settings

    from core.oauth import normalize_redirect_uris

    with override_settings(REQUIRE_HTTPS_REDIRECT_URI=True):
        assert normalize_redirect_uris(
            ["https://example.com/cb", "http://localhost/cb", "http://127.0.0.1:8000/cb"]
        ) == [
            "https://example.com/cb",
            "http://localhost/cb",
            "http://127.0.0.1:8000/cb",
        ]
        for bad in ("http://example.com/cb", "http://192.168.1.10/cb"):
            with pytest.raises(ValueError):
                normalize_redirect_uris([bad])


def test_credential_effective_scopes_checks_registry_client_and_user(monkeypatch):
    from types import SimpleNamespace

    from core.api import credentials as credential_mod

    user = object()
    monkeypatch.setattr(credential_mod, "allowed_scopes_for", lambda u: ["docs.read"])
    client = SimpleNamespace(enabled=True, allowed_scopes="docs.read,docs.text", name="测试")
    cred = credential_mod.Credential(
        kind="oauth", source=SimpleNamespace(id=1), actor_user=user,
        declared_scopes=("docs.read", "docs.text", "unknown.scope"),
        client=client,
    )
    assert cred.effective_scopes() == ["docs.read"]
    # 客户端允许值收窄到不含用户权限对应的 scope 时，有效集立即收缩
    client.allowed_scopes = "docs.text"
    assert cred.effective_scopes() == []
    # 客户端停用后不再有有效 scope
    client.allowed_scopes = "docs.read"
    client.enabled = False
    assert cred.effective_scopes() == []
    service = credential_mod.Credential(
        kind="service", source=SimpleNamespace(id=2, data_scope={}),
        declared_scopes=("docs.read", "unknown.scope"),
    )
    assert service.effective_scopes() == ["docs.read"]
