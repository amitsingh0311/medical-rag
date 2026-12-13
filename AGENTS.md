# AGENTS.md

## Project Context
Read MEDICAL_RAG_DEVELOPMENT_ROADMAP.md before development.

## Development Rules
- Follow the defined architecture.
- Use TypeScript strictly.
- Use Python type hints.
- Follow modular architecture.
- Never bypass authentication.
- Never trust frontend permissions.
- Enforce hospital-level isolation.
- Never expose API keys.
- Write tests for new features.

## RAG Rules
- Always validate citations.
- Support abstention.
- Never retrieve unauthorized documents.
- Evaluate significant RAG changes.
- Never cache patient-specific answers by default.

## Workflow
1. Read roadmap.
2. Read implementation status.
3. Inspect existing code.
4. Plan changes.
5. Implement.
6. Test.
7. Update implementation status.
8. Report results.