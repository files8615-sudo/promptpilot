from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_no_web_storage_token_reads():
    token_files = [
        ROOT / "frontend/src/lib/advancedModesApi.js",
        ROOT / "frontend/src/lib/governanceApi.js",
        ROOT / "frontend/src/components/UsageDashboard.jsx",
        ROOT / "frontend/src/components/PipelineProgress.jsx",
        ROOT / "frontend/src/components/GovernanceDashboard.jsx",
        ROOT / "frontend/src/contexts/AuthContext.jsx",
    ]

    for path in token_files:
        text = path.read_text(encoding="utf-8")
        assert "localStorage" not in text
        assert "sessionStorage" not in text


def test_browser_extension_validates_sender_and_command_allowlist():
    text = (ROOT / "extension/public/background.js").read_text(encoding="utf-8")

    assert "ALLOWED_MESSAGE_TYPES" in text
    assert "isAllowedSender" in text
    assert "sender or command not allowed" in text


def test_vscode_extension_uses_secret_storage_provider():
    extension_text = (ROOT / "extension-vscode/src/extension.ts").read_text(encoding="utf-8")
    api_text = (ROOT / "extension-vscode/src/api.ts").read_text(encoding="utf-8")

    assert "context.secrets.store" in extension_text
    assert "context.secrets.get" in extension_text
    assert "setAuthTokenProvider" in api_text
    assert "useStore.getState().jwtToken" not in api_text
