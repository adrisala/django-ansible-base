"""
Tests for AAP-58641: get_local_assignments() must exclude object-scoped assignments
for models not tracked by the resource registry.

The bug: periodic_resource_sync deletes RoleUserAssignment records for models that are
registered in the RBAC permission_registry (e.g. JobTemplate in AWX, represented by
Inventory in test_app) but absent from the resource registry.  The remote resource
server is not authoritative for those models -- it does not manage their resources --
so the sync should not use the remote result set as the source of truth for their
assignments.  Including them in get_local_assignments() causes them to be placed in
``to_delete`` whenever the remote result does not contain a matching entry.

The fix: get_local_assignments() now calls get_registry_model_names() and skips
object-scoped assignments whose content_type.model is not in that set.
"""

from unittest import mock

import pytest
from django.contrib.auth import get_user_model

from ansible_base.rbac.models import RoleDefinition
from ansible_base.rbac.permission_registry import permission_registry
from ansible_base.resource_registry.tasks.sync import (
    RemoteAssignmentResult,
    SyncExecutor,
    get_local_assignments,
    get_registry_model_names,
)
from test_app.models import Inventory, Organization


@pytest.fixture
def rando(db):
    return get_user_model().objects.create(username='rando_sync_filter')


@pytest.fixture
def inv_admin_rd():
    """Role scoped to Inventory -- a model NOT in the resource registry."""
    inv_ct = permission_registry.content_type_model.objects.get_for_model(Inventory)
    return RoleDefinition.objects.create_from_permissions(
        permissions=['change_inventory', 'view_inventory'],
        name='inventory-admin-for-filter-test',
        content_type=inv_ct,
    )


@pytest.fixture
def org_admin_rd():
    """Role scoped to Organization -- a model that IS in the resource registry."""
    org_ct = permission_registry.content_type_model.objects.get_for_model(Organization)
    return RoleDefinition.objects.create_from_permissions(
        permissions=['change_organization', 'view_organization'],
        name='org-admin-for-filter-test',
        content_type=org_ct,
    )


# ---------------------------------------------------------------------------
# get_registry_model_names()
# ---------------------------------------------------------------------------


def test_get_registry_model_names_includes_org_and_team():
    """Registry model names must include the core shared resource models."""
    names = get_registry_model_names()
    # These models are in RESOURCE_LIST via test_app/resource_api.py
    assert 'organization' in names
    assert 'team' in names
    assert 'user' in names


def test_get_registry_model_names_excludes_inventory():
    """Inventory is NOT in the test_app RESOURCE_LIST; it must not be in the set."""
    names = get_registry_model_names()
    assert 'inventory' not in names


def test_get_registry_model_names_returns_empty_set_when_registry_not_configured():
    """When the registry is not configured, an empty set is returned (not an error)."""
    with mock.patch('ansible_base.resource_registry.tasks.sync.get_registry', return_value=False):
        names = get_registry_model_names()
    assert names == set()


# ---------------------------------------------------------------------------
# get_local_assignments() -- filtering behaviour
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_local_assignments_excludes_non_registry_model_scoped_user_assignment(rando, organization, inventory, inv_admin_rd):
    """An object-scoped RoleUserAssignment for Inventory must be excluded.

    Inventory is not in the resource registry, so the remote server is not
    authoritative for it.  Including it in the local set would cause the sync
    to delete it every time the remote returns a complete result.
    """
    inv_admin_rd.give_permission(rando, inventory)

    assignments = get_local_assignments()

    # The assignment targets Inventory, which is not in the resource registry.
    # It must NOT appear in the local set.
    non_registry_assignments = [a for a in assignments if a.ansible_id_or_pk is not None and a.role_definition_name == inv_admin_rd.name]
    assert non_registry_assignments == [], f"Expected no Inventory-scoped assignments in local set, got: {non_registry_assignments}"


@pytest.mark.django_db
def test_get_local_assignments_includes_registry_model_scoped_user_assignment(rando, organization, org_admin_rd):
    """An object-scoped RoleUserAssignment for Organization must be included.

    Organization IS in the resource registry, so the remote server knows about
    it and should control the sync lifecycle for these assignments.
    """
    org_admin_rd.give_permission(rando, organization)

    assignments = get_local_assignments()

    org_scoped = [a for a in assignments if a.role_definition_name == org_admin_rd.name and a.ansible_id_or_pk is not None]
    assert len(org_scoped) == 1, f"Expected exactly one Organization-scoped user assignment, got: {org_scoped}"


@pytest.mark.django_db
def test_get_local_assignments_excludes_non_registry_model_scoped_team_assignment(organization, inventory, inv_admin_rd, team):
    """An object-scoped RoleTeamAssignment for Inventory must be excluded."""
    inv_admin_rd.give_permission(team, inventory)

    assignments = get_local_assignments()

    non_registry_team_assignments = [
        a for a in assignments if a.ansible_id_or_pk is not None and a.role_definition_name == inv_admin_rd.name and a.assignment_type == 'team'
    ]
    assert non_registry_team_assignments == [], f"Expected no Inventory-scoped team assignments in local set, got: {non_registry_team_assignments}"


@pytest.mark.django_db
def test_get_local_assignments_includes_global_user_assignment(rando):
    """Global (non-object-scoped) assignments must always be included.

    Global assignments have no content_type/object_id and are always managed
    by the remote resource server regardless of model.
    """
    global_rd = RoleDefinition.objects.create_from_permissions(
        permissions=['view_organization'],
        name='global-org-viewer-filter-test',
        content_type=None,
    )
    global_rd.give_global_permission(rando)

    assignments = get_local_assignments()

    global_assignments = [a for a in assignments if a.role_definition_name == global_rd.name and a.ansible_id_or_pk is None]
    assert len(global_assignments) == 1


# ---------------------------------------------------------------------------
# _sync_assignments() -- end-to-end: non-registry assignments are not deleted
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@mock.patch('ansible_base.resource_registry.tasks.sync.create_local_assignment')
@mock.patch('ansible_base.resource_registry.tasks.sync.delete_local_assignment')
def test_sync_assignments_does_not_delete_non_registry_scoped_assignments(
    mock_delete, mock_create, static_api_client, stdout, rando, organization, inventory, inv_admin_rd
):
    """_sync_assignments() must not delete Inventory-scoped user assignments.

    This is the core regression test for AAP-58641.

    Scenario:
    - User has an Inventory Admin assignment (scoped to an Inventory object).
    - Inventory is in the RBAC permission_registry but NOT in the resource
      registry, so the remote server is not authoritative for its assignments.
    - Remote resource server returns a complete result that does not contain
      a matching Inventory assignment (either because it rejected the push, or
      because the identifier format differs).
    - Before the fix: the assignment appears in ``to_delete`` and is erased.
    - After the fix: the assignment is excluded from ``get_local_assignments()``
      so it never enters ``to_delete`` and is preserved.
    """
    mock_delete.return_value = True
    mock_create.return_value = True

    inv_admin_rd.give_permission(rando, inventory)

    with mock.patch(
        'ansible_base.resource_registry.tasks.sync.get_remote_assignments',
        return_value=RemoteAssignmentResult(assignments=set(), is_complete=True),
    ):
        executor = SyncExecutor(api_client=static_api_client, stdout=stdout)
        executor._sync_assignments()

    # The Inventory-scoped assignment must NOT have been passed to delete_local_assignment
    mock_delete.assert_not_called(), "delete_local_assignment was called -- Inventory-scoped assignment was incorrectly deleted"
    assert executor.results["assignments_deleted"] == [0]


@pytest.mark.django_db
@mock.patch('ansible_base.resource_registry.tasks.sync.create_local_assignment')
@mock.patch('ansible_base.resource_registry.tasks.sync.delete_local_assignment')
def test_sync_assignments_still_deletes_registry_scoped_assignments_absent_from_remote(
    mock_delete, mock_create, static_api_client, stdout, rando, organization, org_admin_rd
):
    """Organization-scoped assignments that are absent from the remote result are deleted.

    This verifies that the fix does not over-protect assignments.  When the
    remote says a registry-tracked model's assignment is gone, the local copy
    should be removed.
    """
    mock_delete.return_value = True
    mock_create.return_value = True

    org_admin_rd.give_permission(rando, organization)

    # Remote returns complete result with no Organization assignments
    with mock.patch(
        'ansible_base.resource_registry.tasks.sync.get_remote_assignments',
        return_value=RemoteAssignmentResult(assignments=set(), is_complete=True),
    ):
        executor = SyncExecutor(api_client=static_api_client, stdout=stdout)
        executor._sync_assignments()

    # The Organization-scoped assignment IS in the registry, so it should be deleted
    assert mock_delete.call_count == 1, (
        f"Expected delete_local_assignment to be called once for the Organization assignment, " f"got {mock_delete.call_count} calls"
    )
    assert executor.results["assignments_deleted"] == [1]
