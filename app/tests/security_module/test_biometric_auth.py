"""
Tests for ``BiometricAuthenticator``.

The previous version called ``authenticate_voice()``, ``authenticate_face()``
and ``authenticate_fingerprint()`` — three methods that have never existed on
the class. The real API is ``verify_biometric(user_app_id, method)`` plus the
per-method aliases ``verify_fingerprint`` / ``verify_face`` / ``verify_voice``,
which all delegate to it.

These tests exercise that real API. The platform calls (Windows Hello, Touch ID,
...) are mocked: they cannot run in CI, and what matters here is the
dispatch/guard logic around them.
"""

import unittest
from unittest.mock import patch

from app.security_module.biometric_auth import BiometricAuthenticator


class TestBiometricAuthenticator(unittest.TestCase):

    def setUp(self):
        self.authenticator = BiometricAuthenticator()

    def test_verify_biometric_dispatches_to_the_requested_method(self):
        with patch.object(
            BiometricAuthenticator, "verify_biometric", return_value=True
        ) as mock_verify:
            self.assertTrue(self.authenticator.verify_fingerprint("user-1"))
            mock_verify.assert_called_once_with("user-1", "fingerprint")

    def test_verify_face_alias_uses_face_method(self):
        with patch.object(
            BiometricAuthenticator, "verify_biometric", return_value=False
        ) as mock_verify:
            self.assertFalse(self.authenticator.verify_face("user-2"))
            mock_verify.assert_called_once_with("user-2", "face")

    def test_verify_voice_alias_uses_voice_method(self):
        with patch.object(
            BiometricAuthenticator, "verify_biometric", return_value=True
        ) as mock_verify:
            self.assertTrue(self.authenticator.verify_voice("user-3"))
            mock_verify.assert_called_once_with("user-3", "voice")

    def test_verify_biometric_returns_false_when_method_unavailable(self):
        """An unavailable method must fail closed, not raise."""
        # ``verify_biometric`` checks DB enablement first, then availability, so
        # both guards are stubbed: the first one would otherwise hit the real DB.
        with patch.object(
            BiometricAuthenticator, "is_method_enabled_for_user", return_value=True
        ), patch.object(
            BiometricAuthenticator, "is_method_available", return_value=False
        ):
            self.assertFalse(self.authenticator.verify_biometric("user-4", "face"))

    def test_verify_biometric_returns_false_when_method_disabled_for_user(self):
        with patch.object(
            BiometricAuthenticator, "is_method_available", return_value=True
        ), patch.object(
            BiometricAuthenticator, "is_method_enabled_for_user", return_value=False
        ):
            self.assertFalse(self.authenticator.verify_biometric("user-5", "fingerprint"))

    def test_disable_aliases_delegate_to_disable_biometric_method(self):
        with patch.object(
            BiometricAuthenticator, "disable_biometric_method", return_value=True
        ) as mock_disable:
            self.assertTrue(self.authenticator.disable_fingerprint("user-6"))
            mock_disable.assert_called_once_with("user-6", "fingerprint")


if __name__ == "__main__":
    unittest.main()
