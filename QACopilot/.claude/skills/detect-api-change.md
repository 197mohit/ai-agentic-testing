# Skill: detect-api-change

Detect API contract changes from a git diff.

## Inputs
- Full git diff text
- List of changed files

## What to detect
1. **New endpoints** — new @GetMapping, @PostMapping, @RequestMapping, @RestController
2. **Modified endpoints** — changed path, method, or request/response schema
3. **Removed endpoints** — deleted controller methods
4. **Request model changes** — new/removed/renamed fields in DTOs
5. **Response model changes** — new/removed/renamed fields in response objects
6. **Database schema changes** — new columns, table changes in .sql or entity files
7. **Kafka topic changes** — new/modified consumer/producer configurations

## Output format
```
## API Changes Detected

### New Endpoints
- POST /api/v1/merchant/status/check

### Modified Endpoints
- GET /api/v1/merchant/{id} — added field: `statusCode` in response

### Removed Endpoints
- None

### DB Changes
- Table: merchant_status — new column: last_check_time

### Breaking Changes (P0)
- ...
```

## Notes
- Java patterns: look for annotations in changed .java files
- Spring Boot: @RestController, @RequestMapping, @GetMapping, @PostMapping
- Non-breaking = additive change; Breaking = removal or type change
