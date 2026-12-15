# LoadLens development instructions

Work as a senior full-stack engineer on LoadLens, a mobile-first training-load, recovery and heat-safety monitoring platform for Sri Lankan student athletes.

## Repositories

- `loadlens-fr` uses Next.js, TypeScript, Tailwind CSS and shadcn/ui.
- `loadlens-bk` uses Python, FastAPI and PostgreSQL on Supabase.

## Development rules

1. Inspect the existing repository structure and applicable `AGENTS.md` files before implementing anything.
2. Implement only the feature assigned in the current prompt.
3. Preserve working features and avoid unnecessary refactoring.
4. Follow modular architecture, clean code, SOLID principles and reusable component patterns.
5. Never replace the existing frontend design, landing page, navigation, sidebar, theme or authentication UI without explicit permission.
6. Use existing shadcn/ui components wherever possible.
7. Build responsive, accessible, mobile-first interfaces.
8. Integrate with the real backend. Do not use hardcoded production data or fake API responses.
9. Validate all inputs on both the frontend and backend.
10. Implement loading, empty, success, error and unauthorized states.
11. Enforce authentication, role-based authorization and resource ownership on the backend.
12. Never expose credentials, service-role keys or database connection strings in frontend code.
13. Store secrets in environment variables and maintain `.env.example` files.
14. Use database migrations for schema changes.
15. Version APIs under `/api/v1`.
16. Maintain OpenAPI documentation and generate or synchronize frontend API types.
17. Use UTC timestamps and `Asia/Colombo` as the default display timezone.
18. Prepare all user-facing text for English, Sinhala and Tamil localization.
19. Include unit, integration and relevant end-to-end tests for each feature.
20. Run available linting, type checking, tests and production builds before declaring completion.
21. Treat athlete wellness and injury information as sensitive. Apply least-privilege access, consent, retention and privacy controls.
22. Use LoadLens for decision support. Do not use it for medical diagnosis or injury prediction. Never claim that a score establishes an athlete's medical safety.
23. Document sports-science formulas, thresholds and rule versions and keep them configurable. Never invent clinically validated thresholds.
24. Do not automatically merge, push to main, force-push or delete branches.
25. Do not introduce unnecessary infrastructure, paid services or microservices.

## Feature completion report

For each feature, report all of the following.

- Implemented functionality
- Files created or modified
- Database changes and migrations
- API endpoints
- Environment variables
- Tests executed and actual results
- Manual verification steps
- Remaining limitations
- Suggested Git commit message

Do not claim completion if tests fail or functionality is not implemented.
