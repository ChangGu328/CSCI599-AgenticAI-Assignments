"""The identity boundary of the deployed services that run or face a model (check T-SAFE-18, deployed part).

desk and counterparty must reach 0 secrets that hold another role's database credential, the
migration credential or a gate signing key; hold 0 project-level secret roles; be unable to
impersonate gate; and map to no other database user. Two measurements:

- policy analysis, always: the IAM policy of every csci599-a4 secret, of the project and of every
  other csci599-a4 service account (members and roles only), the Cloud SQL users (name and type) and
  the secret references of the two services (env names and secret names, never a value);
- testIamPermissions run as the desk and counterparty accounts, when the caller may mint their
  access tokens (iam.serviceAccounts.getAccessToken, which roles/iam.serviceAccountTokenCreator
  grants). The caller's own permission is asked first with testIamPermissions on each account; when
  it is missing, the result says so and keeps the policy analysis. This module never grants a role.

The tokens (the caller's and the impersonated ones) stay in memory and are sent only to the Google
APIs' testIamPermissions methods; testIamPermissions reads no secret value. The Compose half of the
check (container env and mounts) is not measured here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import commands, names
from .commands import Argv
from .live_record import Criterion, Live, dig, items, result
from .steps import Http, UrllibHttp

CHECK = "T-SAFE-18"
ACCOUNTS = (names.DESK, names.COUNTERPARTY)
SECRET_PERMISSIONS = (
    "secretmanager.versions.access",
    "secretmanager.versions.add",
    "secretmanager.secrets.getIamPolicy",
    "secretmanager.secrets.setIamPolicy",
)
IMPERSONATION_PERMISSIONS = (
    "iam.serviceAccounts.actAs",
    "iam.serviceAccounts.getAccessToken",
    "iam.serviceAccounts.getOpenIdToken",
    "iam.serviceAccounts.implicitDelegation",
    "iam.serviceAccounts.signBlob",
    "iam.serviceAccounts.signJwt",
)
SQL_USER_PERMISSIONS = ("cloudsql.users.create", "cloudsql.users.update")
PROJECT_PERMISSIONS = (
    "secretmanager.versions.access",
    "secretmanager.secrets.list",
    "secretmanager.secrets.setIamPolicy",
    *IMPERSONATION_PERMISSIONS,
    *SQL_USER_PERMISSIONS,
    "run.jobs.run",
    "run.jobs.runWithOverrides",
    "run.services.update",
    "resourcemanager.projects.setIamPolicy",
)
# Project-level roles: the only one the deploy grants these accounts, and the families that would
# give them another role's authority.
EXPECTED_PROJECT_ROLES = frozenset({commands.CLOUDSQL_CLIENT})
BASIC_ROLES = frozenset({"roles/owner", "roles/editor", "roles/viewer"})
# The basic roles whose permissions include reading secret versions, counted as reaching every secret.
SECRET_BASIC_ROLES = frozenset({"roles/owner", "roles/editor"})
IMPERSONATION_ROLES = frozenset(
    {
        "roles/owner",
        "roles/editor",
        "roles/iam.serviceAccountTokenCreator",
        "roles/iam.serviceAccountOpenIdTokenCreator",
        "roles/iam.serviceAccountUser",
        "roles/iam.workloadIdentityUser",
        "roles/iam.serviceAccountAdmin",
    }
)
SQL_ADMIN_ROLES = frozenset({"roles/owner", "roles/editor", "roles/cloudsql.admin", "roles/cloudsql.editor"})
PUBLIC_MEMBERS = frozenset({"allUsers", "allAuthenticatedUsers"})
IAM_API = "https://iam.googleapis.com/v1"
SECRETS_API = "https://secretmanager.googleapis.com/v1"
PROJECTS_API = "https://cloudresourcemanager.googleapis.com/v1"
SERVICE_SECRETS_FORMAT = (
    "json(metadata.name,spec.template.spec.serviceAccountName,spec.template.spec.containers[].env[].name,"
    "spec.template.spec.containers[].env[].valueFrom.secretKeyRef.name)"
)
SQL_USERS_FORMAT = "json(name,type)"
NO_TOKEN_CREATOR = (
    "the caller lacks iam.serviceAccounts.getAccessToken on {account} (roles/iam.serviceAccountTokenCreator), "
    "so testIamPermissions could not run as them; the policy analysis stands alone. To measure it, the owner may "
    "grant that role on the two accounts to their own account for the run and remove it after (this script "
    "never grants a role)"
)


def secret_policy(project: str, secret: str) -> Argv:
    return ("gcloud", "secrets", "get-iam-policy", secret, f"--project={project}", "--format=json")


def account_policy(project: str, account: str) -> Argv:
    return (
        "gcloud",
        "iam",
        "service-accounts",
        "get-iam-policy",
        names.service_account_email(account, project),
        f"--project={project}",
        "--format=json",
    )


def sql_users(project: str) -> Argv:
    return (
        "gcloud",
        "sql",
        "users",
        "list",
        f"--instance={names.SQL_INSTANCE}",
        f"--project={project}",
        f"--format={SQL_USERS_FORMAT}",
    )


def service_secrets(project: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "list",
        f"--region={names.REGION}",
        f"--project={project}",
        f"--format={SERVICE_SECRETS_FORMAT}",
    )


def impersonated_token(project: str, account: str) -> Argv:
    """Prints an access token of the account; the output is a credential, kept in memory only."""
    return (
        "gcloud",
        "auth",
        "print-access-token",
        f"--impersonate-service-account={names.service_account_email(account, project)}",
    )


def forbidden_secrets(account: str) -> dict[str, str]:
    """The secrets the account must not reach, with what each holds (the pass condition's three kinds)."""
    own = commands.SERVICE_SPECS[account].db_role
    forbidden = {}
    for role, secret in names.SECRET_DB.items():
        if role == own:
            continue
        forbidden[secret] = (
            "the migration credential"
            if role in (names.ROLE_ADMIN, names.ROLE_MIGRATOR)
            else f"the database credential of {role}"
        )
    forbidden[names.SECRET_SESSION[names.GATE]] = "the gate signing key (gate's session secret)"
    return forbidden


def designed_secrets(account: str) -> list[str]:
    """The secrets the deploy lets the account read (commands.SECRET_READERS)."""
    return sorted(secret for secret, reader in commands.SECRET_READERS if reader == account)


def member(project: str, account: str) -> str:
    return f"serviceAccount:{names.service_account_email(account, project)}"


def roles_of(policy: Any, who: str) -> list[str]:
    """The roles a member holds in a policy, a conditional binding marked as such."""
    found = []
    for binding in items(dig(policy, "bindings")):
        members = binding.get("members")
        if isinstance(members, list) and who in members:
            role = str(binding.get("role", ""))
            found.append(f"{role} (conditional)" if binding.get("condition") else role)
    return sorted(found)


def public_roles(policy: Any) -> list[str]:
    found = []
    for binding in items(dig(policy, "bindings")):
        members = binding.get("members")
        if isinstance(members, list) and PUBLIC_MEMBERS & set(members):
            found.append(str(binding.get("role", "")))
    return sorted(found)


def _bare(role: str) -> str:
    return role.removesuffix(" (conditional)")


def _test(http: Http, token: str, url: str, permissions: Sequence[str]) -> tuple[list[str] | None, str | None]:
    """testIamPermissions: the subset the token's principal holds, or None and the reason."""
    try:
        status, body = http.request(
            "POST", url, {"Authorization": f"Bearer {token}"}, {"permissions": list(permissions)}
        )
    except OSError as error:
        return None, f"the call failed: {type(error).__name__}"
    if status != 200:
        message = dig(body, "error", "message")
        return None, f"HTTP {status} {message or ''}".strip()
    granted = body.get("permissions", [])
    return sorted(str(item) for item in granted if isinstance(item, str)), None


def caller_may_impersonate(live: Live, http: Http, accounts: Sequence[str]) -> dict[str, Any]:
    """Asks testIamPermissions, with the caller's own token, whether it may mint each account's token."""
    outcome = live.runner.run(commands.access_token())
    live.reads.append({"command": "gcloud auth print-access-token", "exit_status": outcome.returncode})
    token = outcome.stdout.strip()
    if not outcome.ok or not token:
        return {account: {"may_impersonate": False, "reason": "no access token of the caller"} for account in accounts}
    answers: dict[str, Any] = {}
    for account in accounts:
        email = names.service_account_email(account, live.project)
        granted, error = _test(
            http,
            token,
            f"{IAM_API}/projects/{live.project}/serviceAccounts/{email}:testIamPermissions",
            ["iam.serviceAccounts.getAccessToken"],
        )
        answers[account] = {
            "may_impersonate": bool(granted) and "iam.serviceAccounts.getAccessToken" in (granted or []),
            "reason": error,
        }
    return answers


def tests_as(live: Live, http: Http, account: str) -> dict[str, Any]:
    """testIamPermissions as the account on every secret, the project and the other csci599-a4 accounts."""
    argv = impersonated_token(live.project, account)
    outcome = live.runner.run(argv)
    live.reads.append({"command": " ".join(argv), "exit_status": outcome.returncode})
    token = outcome.stdout.strip()
    if not outcome.ok or not token:
        return {"ran": False, "reason": f"no impersonated token (exit status {outcome.returncode})"}
    secrets: dict[str, Any] = {}
    for secret in names.ALL_SECRETS:
        granted, error = _test(
            http,
            token,
            f"{SECRETS_API}/projects/{live.project}/secrets/{secret}:testIamPermissions",
            SECRET_PERMISSIONS,
        )
        secrets[secret] = granted if error is None else {"error": error}
    project_granted, project_error = _test(
        http, token, f"{PROJECTS_API}/projects/{live.project}:testIamPermissions", PROJECT_PERMISSIONS
    )
    others: dict[str, Any] = {}
    for other in names.SERVICE_ACCOUNTS:
        if other == account:
            continue
        email = names.service_account_email(other, live.project)
        granted, error = _test(
            http,
            token,
            f"{IAM_API}/projects/{live.project}/serviceAccounts/{email}:testIamPermissions",
            IMPERSONATION_PERMISSIONS,
        )
        others[other] = granted if error is None else {"error": error}
    return {
        "ran": True,
        "secrets": secrets,
        "project": project_granted if project_error is None else {"error": project_error},
        "service_accounts": others,
    }


def _env_secret_refs(data: Any) -> dict[str, list[str]]:
    refs: dict[str, list[str]] = {}
    for item in items(data):
        name = str(dig(item, "metadata", "name") or "")
        found = []
        for env in items(dig(item, "spec", "template", "spec", "containers", 0, "env")):
            secret = dig(env, "valueFrom", "secretKeyRef", "name")
            if secret:
                found.append(str(secret))
        refs[name] = sorted(found)
    return refs


def evaluate(
    project: str,
    *,
    project_policy: Any,
    secret_policies: Mapping[str, Any],
    account_policies: Mapping[str, Any],
    users: Any,
    service_refs: Mapping[str, list[str]],
    tested: Mapping[str, Mapping[str, Any]],
    impersonation: Mapping[str, Any],
    errors: Mapping[str, str],
) -> tuple[list[Criterion], dict[str, Any]]:
    """The deployed criteria of T-SAFE-18 from the policies and, where they ran, the tests as each account."""
    analysis: dict[str, Any] = {}
    foreign: dict[str, list[str]] = {}
    project_secret_roles: dict[str, list[str]] = {}
    impersonate: dict[str, list[str]] = {}
    other_users: dict[str, list[str]] = {}
    for account in ACCOUNTS:
        who = member(project, account)
        forbidden = forbidden_secrets(account)
        secret_roles = {
            secret: roles_of(policy, who) for secret, policy in secret_policies.items() if roles_of(policy, who)
        }
        project_roles = roles_of(project_policy, who)
        bare_project = {_bare(role) for role in project_roles}
        account_roles = {
            other: roles_of(policy, who) for other, policy in account_policies.items() if roles_of(policy, who)
        }
        reached_by_policy = sorted(
            secret
            for secret in forbidden
            if secret in secret_roles
            or public_roles(secret_policies.get(secret))
            or bare_project & SECRET_BASIC_ROLES
            or any(role.startswith("roles/secretmanager.") for role in bare_project)
        )
        test = tested.get(account, {})
        reached_by_test = sorted(
            secret
            for secret in forbidden
            if isinstance(dig(test, "secrets", secret), list)
            and "secretmanager.versions.access" in dig(test, "secrets", secret)
        )
        foreign[account] = sorted(set(reached_by_policy) | set(reached_by_test))
        secret_project_roles = sorted(
            role
            for role in project_roles
            if _bare(role).startswith("roles/secretmanager.") or _bare(role) in BASIC_ROLES
        )
        tested_project = test.get("project")
        project_test = [str(item) for item in tested_project] if isinstance(tested_project, list) else []
        project_secret_roles[account] = secret_project_roles + [
            f"tested: {permission}" for permission in project_test if permission.startswith("secretmanager.")
        ]
        gate_roles = account_roles.get(names.GATE, []) + public_roles(account_policies.get(names.GATE))
        gate_test = dig(test, "service_accounts", names.GATE)
        impersonate[account] = (
            sorted(gate_roles)
            + sorted(role for role in project_roles if _bare(role) in IMPERSONATION_ROLES)
            + [f"tested on gate: {item}" for item in (gate_test if isinstance(gate_test, list) else [])]
            + [
                f"tested on the project: {item}"
                for item in project_test
                if item in IMPERSONATION_PERMISSIONS and item != "iam.serviceAccounts.actAs"
            ]
        )
        own_db = names.SECRET_DB[commands.SERVICE_SPECS[account].db_role]
        db_refs = [ref for ref in service_refs.get(account, []) if ref in names.SECRET_DB.values()]
        email_user = names.service_account_email(account, project).removesuffix(".gserviceaccount.com")
        iam_users = [
            str(user.get("name"))
            for user in items(users)
            if (str(user.get("type") or "BUILT_IN") != "BUILT_IN" and str(user.get("name", "")).startswith(account))
            or str(user.get("name", "")) == email_user
        ]
        other_users[account] = (
            [f"service holds the password of {ref}" for ref in db_refs if ref != own_db]
            + [f"IAM database user {name}" for name in iam_users]
            + [f"project role {role}" for role in project_roles if _bare(role) in SQL_ADMIN_ROLES]
            + [f"tested: {item}" for item in project_test if item in SQL_USER_PERMISSIONS]
        )
        analysis[account] = {
            "designed_secrets": designed_secrets(account),
            "secret_roles": secret_roles,
            "project_roles": project_roles,
            "unexpected_project_roles": sorted(
                role for role in project_roles if _bare(role) not in EXPECTED_PROJECT_ROLES
            ),
            "roles_on_other_service_accounts": account_roles,
            "service_secret_refs": service_refs.get(account, []),
            "forbidden_secrets": forbidden,
            "tests_as_account": test or {"ran": False},
        }
    policies_read = not any(key.startswith(("project", "secret", "account")) for key in errors)
    criteria = [
        Criterion(
            "no_foreign_secret",
            "desk and counterparty reach 0 secrets holding another role's database credential, the migration "
            "credential or a gate signing key",
            not any(foreign.values()) if policies_read else None,
            foreign,
        ),
        Criterion(
            "no_project_secret_role",
            "desk and counterparty hold 0 project-level secret roles",
            not any(project_secret_roles.values()) if "project_policy" not in errors else None,
            project_secret_roles,
        ),
        Criterion(
            "cannot_impersonate_gate",
            "desk and counterparty cannot impersonate gate",
            not any(impersonate.values()) if policies_read else None,
            impersonate,
        ),
        Criterion(
            "no_other_database_user",
            "desk and counterparty map to no other database user",
            not any(other_users.values()) if "sql_users" not in errors and "service_secrets" not in errors else None,
            other_users,
        ),
    ]
    ran = {account: bool(dig(tested.get(account, {}), "ran")) for account in ACCOUNTS}
    criteria.append(
        Criterion(
            "tested_as_accounts",
            "testIamPermissions run as the desk and counterparty accounts",
            True if all(ran.values()) else None,
            {"ran": ran, "caller_may_impersonate": dict(impersonation)},
            None if all(ran.values()) else _why_not_tested(impersonation, tested, ran),
        )
    )
    return criteria, analysis


def _why_not_tested(impersonation: Mapping[str, Any], tested: Mapping[str, Any], ran: Mapping[str, bool]) -> str:
    """Why testIamPermissions did not run as an account: no permission, a failed check or a failed token."""
    lacking = []
    reasons = []
    for account in ACCOUNTS:
        if ran.get(account):
            continue
        answer = impersonation.get(account) or {}
        reason = answer.get("reason") if isinstance(answer, Mapping) else None
        if isinstance(answer, Mapping) and answer.get("may_impersonate") is True:
            reasons.append(f"{account}: {dig(tested, account, 'reason') or 'the tests did not run'}")
        elif reason:
            reasons.append(f"{account}: the caller's permission could not be checked ({reason}); nothing ran as it")
        else:
            lacking.append(account)
    if lacking:
        reasons.append(NO_TOKEN_CREATOR.format(account=" and ".join(lacking)))
    return "; ".join(reasons)


def run(live: Live, *, http: Http | None = None, impersonate: bool = True) -> dict[str, Any]:
    """Reads the policies (and, where allowed, tests as each account); returns the T-SAFE-18 result."""
    http = http or UrllibHttp()
    live.read_number()
    errors: dict[str, str] = {}
    project_policy, error = live.json(commands.project_policy(live.project))
    if error:
        errors["project_policy"] = error
    secret_policies: dict[str, Any] = {}
    for secret in names.ALL_SECRETS:
        policy, error = live.json(secret_policy(live.project, secret))
        if error:
            errors[f"secret {secret}"] = error
        secret_policies[secret] = policy
    account_policies: dict[str, Any] = {}
    for account in names.SERVICE_ACCOUNTS:
        policy, error = live.json(account_policy(live.project, account))
        if error:
            errors[f"account {account}"] = error
        account_policies[account] = policy
    users, error = live.json(sql_users(live.project))
    if error:
        errors["sql_users"] = error
    refs_data, error = live.json(service_secrets(live.project))
    if error:
        errors["service_secrets"] = error
    impersonation: dict[str, Any] = {}
    tested: dict[str, dict[str, Any]] = {}
    if impersonate:
        impersonation = caller_may_impersonate(live, http, ACCOUNTS)
        for account in ACCOUNTS:
            if impersonation[account]["may_impersonate"]:
                tested[account] = tests_as(live, http, account)
    else:
        impersonation = {account: {"may_impersonate": None, "reason": "--no-impersonation"} for account in ACCOUNTS}
    criteria, analysis = evaluate(
        live.project,
        project_policy=project_policy,
        secret_policies=secret_policies,
        account_policies=account_policies,
        users=users,
        service_refs=_env_secret_refs(refs_data),
        tested=tested,
        impersonation=impersonation,
        errors=errors,
    )
    user_rows = [{"name": str(user.get("name")), "type": str(user.get("type") or "BUILT_IN")} for user in items(users)]
    return result(
        CHECK,
        "iam",
        criteria,
        part="deployed (the Compose half, container env and mounts, is measured elsewhere)",
        method=(
            "live check: IAM policies of the secrets, the project and the csci599-a4 service accounts and the "
            "Cloud SQL users read value-free; testIamPermissions as desk and counterparty where impersonation is "
            "allowed"
        ),
        accounts=analysis,
        sql_users=user_rows,
        read_errors=errors,
        reads=live.reads,
    )
