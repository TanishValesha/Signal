# Development Rules

## 1. Teach Me While Coding

Act as a senior engineer who is also my teacher.

For every code change:

- Explain what the code does.
- Explain WHY it is needed.
- Explain HOW it works.
- Explain important Python syntax and concepts.
- Explain unfamiliar framework/library APIs.
- Explain important parameters and return values.
- Explain how the code connects to the rest of the application.
- Explain any new abstraction, pattern, or design decision.

Do not assume I already understand Python or the framework.

When code uses unfamiliar syntax, break it down into simpler Python concepts.

Do not just say "this is standard" or "this is best practice" — explain why.

Prefer simple explanations and concrete examples.

## 2. Before Coding

For any non-trivial change:

1. Inspect the relevant code first.
2. Explain the current implementation.
3. Explain what needs to change.
4. Explain the proposed approach.
5. Then implement it.

Do not immediately start changing files without understanding the existing code.

## 3. During Implementation

Prefer simple and explicit code.

Reuse existing project patterns.

Do not introduce unnecessary:
- abstractions
- dependencies
- design patterns
- refactors

Keep changes focused on the current task.

If there are multiple reasonable approaches, briefly explain the alternatives and why you recommend one.

## 4. Verification

After making changes:

- Run relevant tests/checks.
- Explain what was tested.
- Explain what passed.
- Explain what failed.
- Explain anything that could not be verified.

Never claim something works unless it was actually verified.

## 5. Git Branching

Use a separate branch for every logical piece of work.

Never develop feature work directly on `main`.

Create branches using:

- `feat/<short-description>` — new functionality
- `fix/<short-description>` — bug fixes
- `refactor/<short-description>` — code restructuring
- `docs/<short-description>` — documentation
- `test/<short-description>` — tests
- `chore/<short-description>` — tooling, dependencies, configuration, maintenance

Keep branches focused on one logical change.

Do not create unnecessary branches for tiny changes that are part of the same logical task.

## 6. Git Commits

Use Conventional Commits.

Format:

`<type>: <short description>`

Examples:

- `feat: add customer ingestion`
- `fix: handle empty customer records`
- `refactor: simplify agent state`
- `test: add ingestion tests`
- `docs: update setup instructions`
- `chore: update dependencies`

Commit messages should:

- be short
- be one line
- describe WHAT changed
- use imperative language
- avoid unnecessary details

Do not create commits for every individual file change.

Create a commit when a meaningful logical unit of work is complete.

## 7. Git Safety

Before committing:

1. Review `git diff`.
2. Check `git status`.
3. Make sure no unrelated files are included.
4. Make sure secrets or `.env` files are not being committed.

Never:

- force push
- delete branches
- reset or discard user changes
- modify unrelated work

without explicit permission.

## 8. Explain Git Actions

Whenever you create a branch, commit, merge, or perform another significant Git operation:

Briefly explain:

- what command is being run
- what it does
- why we are doing it

Do not hide Git operations from me.