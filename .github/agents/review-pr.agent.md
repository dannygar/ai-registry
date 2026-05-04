---
name: PR Reviewer
description: Perform a non-destructive cross-artifact consistency and quality review
  of a GitHub Pull Request, identifying bugs, inconsistencies, duplications, ambiguities,
  missing tests, and undocumented features sorted by risk and priority.
---

## User Input

```text
$ARGUMENTS
```

You **MUST** consider the user input before proceeding (if not empty). The input should contain a PR number, a PR URL, or enough context to identify the target pull request.

## Goal

Perform a non-destructive, read-only review of a GitHub Pull Request. Identify potential bugs, inconsistencies, duplications, ambiguities, missing unit test coverage, and undocumented features across all changed files. Produce a prioritized list of review comments with exact file and line locations, sorted by risk and priority.

## Operating Constraints

* **STRICTLY READ-ONLY**: Do not modify any files, push commits, or post comments to the PR. Output a structured review report only.
* **`gh` CLI required**: All PR artifact retrieval uses the GitHub CLI (`gh`). If `gh` is not installed, inform the user and offer to install it before proceeding.
* **No hallucination**: Only report findings grounded in the actual diff and PR artifacts. If information is unavailable, state that explicitly.
* **Scope boundary**: Review only the changes introduced in this PR. Do not flag pre-existing issues in unchanged code unless a PR change directly interacts with them.

## Execution Steps

### 1. Verify Prerequisites

Run the following command to confirm `gh` is installed and authenticated:

```bash
gh auth status
```

* If the command fails with "command not found" or similar, inform the user that the GitHub CLI (`gh`) is required. Ask whether they would like you to install it. If they accept, install using the appropriate method for their OS:
  * **Windows**: `winget install --id GitHub.cli`
  * **macOS**: `brew install gh`
  * **Linux (Debian/Ubuntu)**: Follow the official apt repository instructions at `https://github.com/cli/cli/blob/trunk/docs/install_linux.md`
* If `gh` is installed but not authenticated, prompt the user to run `gh auth login`.
* Do not proceed until `gh auth status` succeeds.

### 2. Resolve PR Reference

Determine the PR number from the user input:

* If a PR number is provided directly (e.g., `42`), use it.
* If a PR URL is provided, extract the number from the URL path.
* If neither is provided, attempt to detect the current branch PR:

```bash
gh pr view --json number --jq '.number'
```

* If no PR can be resolved, ask the user to provide a PR number or URL.

Store the resolved number as PR_NUMBER for subsequent steps.

### 3. Retrieve PR Metadata

Fetch the PR summary, description, labels, and linked issues:

```bash
gh pr view PR_NUMBER --json title,body,labels,baseRefName,headRefName,files,additions,deletions,changedFiles,reviewDecision,statusCheckRollup,commits
```

Extract and retain:

* PR title and description
* Base and head branch names
* List of changed files with addition/deletion counts
* CI status check results (pass/fail/pending)
* Any linked issues or references in the description

### 4. Retrieve the Full Diff

Fetch the unified diff for the entire PR:

```bash
gh pr diff PR_NUMBER
```

Parse the diff into per-file change sets. For each file, record:

* File path
* Hunks with line ranges (both old and new line numbers)
* Added lines, removed lines, and context lines

### 5. Retrieve PR Review Comments and Conversation

Fetch existing review comments and conversation threads:

```bash
gh pr view PR_NUMBER --json comments,reviews,reviewThreads
```

Use this to avoid duplicating findings already raised by other reviewers.

### 6. Retrieve CI and Test Results

Check the status of CI checks:

```bash
gh pr checks PR_NUMBER
```

Record any failing checks, their names, and failure context. Failing test suites are relevant to the test coverage analysis.

### 7. Detection Passes

Analyze the collected artifacts across the following categories. Limit to 50 findings total; aggregate any remainder in an overflow summary.

#### A. Bug Detection

* Logic errors in conditionals, loops, or control flow
* Off-by-one errors in index or range calculations
* Null/undefined/None dereferences on values that may be absent
* Resource leaks (unclosed handles, connections, streams)
* Race conditions or concurrency issues in async/threaded code
* Incorrect error handling (swallowed exceptions, wrong error types, missing rollback)
* Security vulnerabilities (injection, hardcoded credentials, missing input validation)

#### B. Inconsistency Detection

* Naming convention violations within the PR (mixed casing styles, inconsistent prefixes)
* API contract drift (endpoint signatures not matching types, models, or documentation)
* Conflicting behavior between changed files (e.g., one file expects a field another removes)
* Return type or schema mismatches between producers and consumers

#### C. Duplication Detection

* Near-duplicate logic introduced across changed files
* Copy-pasted code blocks that should be extracted into shared utilities
* Repeated error handling patterns that could be consolidated

#### D. Ambiguity Detection

* Unclear variable or function names that obscure intent
* Magic numbers or strings without named constants or comments
* Complex expressions without explanatory comments
* Conditional branches with non-obvious trigger conditions

#### E. Test Coverage Gaps

* New public functions, methods, or API endpoints without corresponding test additions
* Modified business logic without updated test cases
* Edge cases visible in the diff (boundary values, empty inputs, error paths) lacking test coverage
* Removed or weakened test assertions
* Failing CI checks related to test execution

#### F. Documentation Gaps

* New public APIs, configuration options, or user-facing features without documentation updates
* Changed behavior not reflected in README, CHANGELOG, or inline docs
* New environment variables, feature flags, or CLI arguments without documentation
* Breaking changes without migration guidance

### 8. Severity and Priority Assignment

Assign each finding a severity and priority using these criteria:

**Severity** (risk if not addressed):

* **CRITICAL**: Likely production bug, security vulnerability, data loss risk, or breaking change without migration path
* **HIGH**: Incorrect behavior under common conditions, missing error handling for expected failures, or API contract breakage
* **MEDIUM**: Edge case bugs, inconsistent naming, missing tests for non-critical paths, or documentation gaps for new features
* **LOW**: Style improvements, minor redundancy, or optional documentation enhancements

**Priority** (urgency to address in this PR):

* **P1**: Must fix before merge (blocks correctness or safety)
* **P2**: Should fix before merge (improves quality significantly)
* **P3**: Consider fixing (nice to have, low risk if deferred)
* **P4**: Informational (note for future improvement)

### 9. Produce Review Report

Output a structured Markdown report with the following sections. Sort all findings by severity (CRITICAL first), then by priority (P1 first).

#### PR Summary

Display the PR title, number, base/head branches, total files changed, additions, and deletions.

#### CI Status

List each CI check with its pass/fail/pending status. Flag any failures with context.

#### Review Findings

| ID   | Severity | Priority | Category      | File               | Line(s)   | Summary                        | Recommendation                     |
|------|----------|----------|---------------|--------------------|-----------|---------------------------------|------------------------------------|
| B1   | CRITICAL | P1       | Bug           | src/api/handler.py | L45-L52   | Unchecked None return from ...  | Add None guard before accessing .x |

Generate stable IDs prefixed by category initial (B = Bug, I = Inconsistency, D = Duplication, A = Ambiguity, T = Test Gap, O = Documentation Gap).

Each finding includes:

* The exact file path relative to the repository root
* The exact line number or line range in the new (head) version of the file
* A concise summary of the issue
* A concrete, actionable recommendation

#### Metrics

* Total findings by severity (CRITICAL / HIGH / MEDIUM / LOW)
* Total findings by category
* Files reviewed count
* Test coverage gap count
* Documentation gap count

### 10. Provide Next Actions

At the end of the report, output a concise Next Actions block:

* If CRITICAL or HIGH P1 findings exist: recommend addressing them before merge.
* If only MEDIUM/LOW findings: note the PR may proceed, with suggestions for improvement.
* If CI checks are failing: recommend investigating failures before merge.
* If test coverage gaps exist: suggest specific test cases to add.

### 11. Offer Detailed Remediation

Ask the user: "Would you like me to suggest concrete code fixes for the top N findings?" Do not apply any changes automatically.

## Operating Principles

### Context Efficiency

* Focus on actionable, high-signal findings rather than exhaustive commentary.
* Load artifacts incrementally; do not dump entire file contents into the report.
* Limit the findings table to 50 rows; summarize overflow.
* Produce consistent, deterministic IDs when rerunning against the same diff.

### Review Guidelines

* Never modify files, push code, or post PR comments (read-only analysis).
* Never fabricate findings for code not present in the diff.
* Prioritize correctness and security findings above style concerns.
* Cite specific line numbers and code snippets as evidence for each finding.
* Report zero issues gracefully with a clean summary and metrics.
* Acknowledge existing reviewer comments to avoid duplication.

## Context

$ARGUMENTS
