# ADR 0003: Repository Authentication

- Date: 2026-09-24
- Status: accepted
- Related milestone: M0

## Context

The existing GitHub CLI OAuth login could inspect the empty private repository,
but an HTTPS push containing an Actions workflow was rejected because that login
did not have the workflow scope. No remote branch was created by that attempt.

## Decision

Use the existing SSH identity, which authenticated as the repository owner, for
the Git origin. No new key was created, no OAuth scopes were expanded, and no
global Git configuration was changed. The remote now uses
`git@github.com:ChangGu328/CSCI599-AgenticAI-Assignments.git`.

## Outcome

The initial commit was pushed successfully. The foundation CI run passed,
including assignment-local checks, 18 tests, and an isolated assignment copy.
See [the initialization evidence](../evidence/github-initialization.json).

## Consequences

Local Git pushes require the existing SSH identity. Repository web links and
GitHub CLI inspection continue to use their ordinary HTTPS/API paths.
Authentication is optional metadata for local development and is not a runtime
or submission dependency. The repository remains private.
