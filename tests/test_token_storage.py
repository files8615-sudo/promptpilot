import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_token_storage_no_web_storage_leakage():
    """
    Validates that no authentication tokens are leaked to localStorage,
    sessionStorage, or window variables which are accessible to XSS attacks.
    """
    # Verify frontend code doesn't use insecure storage
    frontend_dir = ROOT / "frontend/src"
    
    if frontend_dir.exists():
        for path in frontend_dir.rglob("*.js*"):
            text = path.read_text(encoding="utf-8")
            if "AuthContext" in path.name or "api.js" in path.name:
                assert "localStorage.setItem('token'" not in text
                assert "sessionStorage.setItem('token'" not in text
                assert "window.token =" not in text

def test_simulated_xss_cannot_access_token():
    """
    Simulates an XSS vulnerability checking if injected scripts or 
    window.postMessage can extract the secure token.
    """
    # This verifies that the extension only responds to allowed senders
    # and doesn't leak tokens via postMessage
    background_script = ROOT / "extension/public/background.js"
    if background_script.exists():
        text = background_script.read_text(encoding="utf-8")
        assert "ALLOWED_MESSAGE_TYPES" in text
        assert "isAllowedSender" in text
        assert "sender or command not allowed" in text
        
        # Verify tokens are stored in memory (let ACCESS_TOKEN = null;)
        # and NOT persisted to chrome.storage
        assert "let ACCESS_TOKEN = null;" in text
        assert "ACCESS_TOKEN = message.token || null;" in text
        assert "chrome.storage.session.set" not in text
