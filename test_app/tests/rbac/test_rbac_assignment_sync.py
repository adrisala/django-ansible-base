"""
Unit tests for AAP-60808: Graceful error handling in maybe_reverse_sync_assignment
and maybe_reverse_sync_unassignment.

Tests verify that reverse-sync failures for role assignments and unassignments
are caught and logged as warnings rather than propagating as 500 errors.
This matches the pattern already used by maybe_reverse_sync_object_deletion.
"""

import logging
from unittest.mock import MagicMock, patch

import pytest
from django.test.utils import override_settings

# Make reverse sync fixtures available
from test_app.tests.resource_registry.conftest import enable_reverse_sync  # noqa: F401


@pytest.mark.django_db
def test_sync_assignment_handles_exception_gracefully(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that maybe_reverse_sync_assignment catches exceptions from the sync
    client and logs a warning instead of raising a 500 error.
    """
    assignment = inv_rd.give_permission(rando, inventory)

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = Exception("Connection refused")

                from ansible_base.rbac.sync import maybe_reverse_sync_assignment

                # Should not raise exception
                try:
                    maybe_reverse_sync_assignment(assignment)
                except Exception as e:
                    pytest.fail(f"maybe_reverse_sync_assignment should handle exceptions gracefully, but raised: {e}")


@pytest.mark.django_db
def test_sync_assignment_logs_warning_on_failure(inventory, rando, inv_rd, enable_reverse_sync, caplog):  # noqa: F811
    """
    Test that a warning is logged when sync_assignment fails.
    """
    assignment = inv_rd.give_permission(rando, inventory)

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = Exception("Gateway error")

                from ansible_base.rbac.sync import maybe_reverse_sync_assignment

                with caplog.at_level(logging.WARNING, logger='ansible_base.rbac.sync'):
                    maybe_reverse_sync_assignment(assignment)

                assert any("Failed to sync assignment" in record.message for record in caplog.records)


@pytest.mark.django_db
def test_sync_assignment_success(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that maybe_reverse_sync_assignment works correctly on success.
    """
    assignment = inv_rd.give_permission(rando, inventory)

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_response = MagicMock()
                mock_response.status_code = 200
                mock_response.json.return_value = {'message': 'ok'}
                mock_request.return_value = mock_response

                from ansible_base.rbac.sync import maybe_reverse_sync_assignment

                # Should complete without error
                maybe_reverse_sync_assignment(assignment)

                assert mock_request.called


@pytest.mark.django_db
def test_sync_assignment_handles_http_error(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that maybe_reverse_sync_assignment handles HTTPError from raise_if_bad_request.
    This is the specific scenario from AAP-60808 where the Gateway returns a non-2xx
    response and raise_for_status() raises HTTPError.
    """
    import requests

    assignment = inv_rd.give_permission(rando, inventory)

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = requests.exceptions.HTTPError("400 Bad Request")

                from ansible_base.rbac.sync import maybe_reverse_sync_assignment

                # Should not raise
                try:
                    maybe_reverse_sync_assignment(assignment)
                except requests.exceptions.HTTPError:
                    pytest.fail("maybe_reverse_sync_assignment should handle HTTPError gracefully")


@pytest.mark.django_db
def test_sync_unassignment_handles_exception_gracefully(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that maybe_reverse_sync_unassignment catches exceptions from the sync
    client and logs a warning instead of raising a 500 error.
    """
    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = Exception("Connection refused")

                from ansible_base.rbac.sync import maybe_reverse_sync_unassignment

                # Should not raise exception
                try:
                    maybe_reverse_sync_unassignment(inv_rd, rando, inventory)
                except Exception as e:
                    pytest.fail(f"maybe_reverse_sync_unassignment should handle exceptions gracefully, but raised: {e}")


@pytest.mark.django_db
def test_sync_unassignment_logs_warning_on_failure(inventory, rando, inv_rd, enable_reverse_sync, caplog):  # noqa: F811
    """
    Test that a warning is logged when sync_unassignment fails.
    """
    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = Exception("Gateway error")

                from ansible_base.rbac.sync import maybe_reverse_sync_unassignment

                with caplog.at_level(logging.WARNING, logger='ansible_base.rbac.sync'):
                    maybe_reverse_sync_unassignment(inv_rd, rando, inventory)

                assert any("Failed to sync unassignment" in record.message for record in caplog.records)


@pytest.mark.django_db
def test_sync_unassignment_handles_http_error(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that maybe_reverse_sync_unassignment handles HTTPError gracefully.
    """
    import requests

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = requests.exceptions.HTTPError("400 Bad Request")

                from ansible_base.rbac.sync import maybe_reverse_sync_unassignment

                # Should not raise
                try:
                    maybe_reverse_sync_unassignment(inv_rd, rando, inventory)
                except requests.exceptions.HTTPError:
                    pytest.fail("maybe_reverse_sync_unassignment should handle HTTPError gracefully")


@pytest.mark.django_db
def test_sync_assignment_skipped_when_reverse_sync_disabled(inventory, rando, inv_rd):
    """
    Test that sync is skipped entirely when reverse sync is disabled.
    """
    assignment = inv_rd.give_permission(rando, inventory)

    with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
        with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
            from ansible_base.rbac.sync import maybe_reverse_sync_assignment

            maybe_reverse_sync_assignment(assignment)

            # Should not make any requests when reverse sync disabled
            mock_request.assert_not_called()


@pytest.mark.django_db
def test_sync_unassignment_skipped_when_reverse_sync_disabled(inventory, rando, inv_rd):
    """
    Test that unassignment sync is skipped when reverse sync is disabled.
    """
    with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
        with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
            from ansible_base.rbac.sync import maybe_reverse_sync_unassignment

            maybe_reverse_sync_unassignment(inv_rd, rando, inventory)

            # Should not make any requests when reverse sync disabled
            mock_request.assert_not_called()


@pytest.mark.django_db
def test_sync_assignment_handles_timeout(inventory, rando, inv_rd, enable_reverse_sync):  # noqa: F811
    """
    Test that sync handles request timeouts gracefully.
    """
    import requests

    assignment = inv_rd.give_permission(rando, inventory)

    with enable_reverse_sync():
        with override_settings(RESOURCE_SERVER={'URL': 'http://gateway.example.com', 'SECRET_KEY': 'test-secret'}):
            with patch('ansible_base.resource_registry.rest_client.ResourceAPIClient._make_request') as mock_request:
                mock_request.side_effect = requests.exceptions.Timeout("Request timed out")

                from ansible_base.rbac.sync import maybe_reverse_sync_assignment

                # Should handle timeout without raising
                try:
                    maybe_reverse_sync_assignment(assignment)
                except requests.exceptions.Timeout:
                    pytest.fail("maybe_reverse_sync_assignment should handle timeouts gracefully")
