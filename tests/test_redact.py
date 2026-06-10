from contexthub.redact import redact, redact_message
from contexthub.schema import Message


def test_redacts_provider_keys():
    cases = {
        "aws AKIAIOSFODNN7EXAMPLE here": "aws-key",
        "key=AIzaSyA1234567890abcdefghijklmnopqrstuv": "google-key",
        "token ghp_abcdefghijklmnopqrstuvwxyz0123456789": "github-token",
        "slack xoxb-1234567890-abcdef": "slack-token",
        "openai sk-proj-abc123def456ghi789jkl012": "openai-key",
        "stripe sk_live_abcdefghijklmnopqrstu": "stripe-key",
        "npm npm_abcdefghijklmnopqrstuvwxyz0123456789": "npm-token",
    }
    for text, kind in cases.items():
        out = redact(text)
        assert f"[REDACTED:{kind}]" in out, f"{kind} not caught in: {out}"


def test_redacts_jwt_bearer_and_private_key():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert "[REDACTED:jwt]" in redact(f"auth: {jwt}")
    assert "[REDACTED:bearer-token]" in redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456")
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQ\n-----END RSA PRIVATE KEY-----"
    out = redact(f"here {key} done")
    assert "[REDACTED:private-key]" in out and "MIIEpAIBAAKCAQ" not in out


def test_redacts_env_assignments_keeps_name():
    out = redact("DEBUG=true\nAPI_KEY=supersecret123\nDB_PASSWORD=hunter2hunter2")
    assert "API_KEY=[REDACTED:env-secret]" in out
    assert "DB_PASSWORD=[REDACTED:env-secret]" in out
    assert "DEBUG=true" in out
    assert "supersecret123" not in out


def test_leaves_normal_code_alone():
    benign = (
        "commit ea34ef8559956ea9ff4a80fd105ebf3d2eabc182 fixed it\n"
        "hash c04ae84b6291800d728a3a984e6274f35e160c3b07fc993831adbc207cc277e0\n"
        "def display_tree(levels): pass\n"
        "pip install requests==2.31.0"
    )
    assert redact(benign) == benign


def test_lowercase_code_assignments_untouched():
    code = (
        "password_hasher = PasswordHasher()\n"
        "token = get_token(request)\n"
        "secret=compute_secret()"
    )
    assert redact(code) == code


def test_redact_message_covers_all_fields():
    m = Message(
        id="m1", provider="codex", session_id="s", project_path="/x", role="tool",
        content="key is AKIAIOSFODNN7EXAMPLE",
        timestamp="t",
        tool_calls=[{"id": "t1", "name": "Bash", "input": "export TOKEN ghp_abcdefghijklmnopqrstuvwxyz0123456789"}],
        raw='{"content": "AKIAIOSFODNN7EXAMPLE"}',
    )
    redact_message(m)
    assert "AKIA" not in m.content and "AKIA" not in m.raw
    assert "ghp_" not in m.tool_calls[0]["input"]
