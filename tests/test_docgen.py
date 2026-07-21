from __future__ import annotations

from bqlooker.blueprint import Blueprint
from bqlooker.config import Settings
from bqlooker.docgen import (
    CONSULTANT_ROLES,
    render_client_authorization,
    render_internal_runbook,
    write_documents,
)
from bqlooker.environment import Environment


def test_the_client_document_names_every_role_and_says_why(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_client_authorization(environment, standard_blueprint)
    for role in CONSULTANT_ROLES:
        assert role["role"] in body
        assert role["why"] in body


def test_the_client_document_names_the_consultant_and_every_dataset(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_client_authorization(environment, standard_blueprint)
    assert environment.consultant_email in body
    for spec in environment.desired_datasets(standard_blueprint):
        assert spec.dataset_id in body


def test_the_client_document_explains_how_to_revoke_access(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    # A client asked to grant standing access to their cloud account needs the exit path in
    # the same document as the request, not on request.
    body = render_client_authorization(environment, standard_blueprint)
    assert "Removing access later" in body
    assert "revoke" in body.lower()


def test_the_client_document_warns_that_location_is_permanent(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_client_authorization(environment, standard_blueprint)
    assert environment.location in body
    assert "cannot be changed" in body


def test_the_client_document_carries_no_wolfpack_internals(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_client_authorization(environment, standard_blueprint)
    assert "Wolfpack" not in body
    assert "bql " not in body
    # Layer descriptions are shared between both documents, so consultant-side phrasing
    # leaks straight into the client's copy unless the blueprint stays audience-neutral.
    # "we"/"us" meaning the client is fine — the document is written for them to read aloud.
    # What must not appear is the consultant referring to the client in the third person.
    for phrase in ("the client gave", "the client's", "the client provided"):
        assert phrase not in body


def test_a_missing_consultant_email_is_visible_rather_than_blank(
    standard_blueprint: Blueprint,
) -> None:
    env = Environment(slug="acme", display_name="Acme", project_id="acme-analytics-4821")
    body = render_client_authorization(env, standard_blueprint)
    assert "<consultant email not set>" in body


def test_the_internal_runbook_is_marked_internal(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_internal_runbook(environment, standard_blueprint)
    assert "Do not send to the client" in body
    assert environment.project_id in body


def test_the_internal_runbook_lists_the_layers_and_their_commands(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    body = render_internal_runbook(environment, standard_blueprint)
    for spec in environment.desired_datasets(standard_blueprint):
        assert spec.dataset_id in body
    assert f"bql apply {environment.slug} --no-dry-run" in body


def test_write_documents_produces_both_files(
    settings: Settings, environment: Environment, standard_blueprint: Blueprint
) -> None:
    written = write_documents(settings, environment, standard_blueprint)

    assert {path.name for path in written} == {"client-authorization.md", "internal-runbook.md"}
    assert all(path.exists() and path.read_text(encoding="utf-8") for path in written)
    assert all(path.parent.name == environment.slug for path in written)
