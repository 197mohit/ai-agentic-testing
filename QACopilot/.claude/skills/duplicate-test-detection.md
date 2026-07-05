# Skill: duplicate-test-detection

Detect if a proposed test case already exists in pgp_automation.

## Inputs
- Proposed test class name + method name
- Proposed assertion / test scenario description
- pgp_automation test directory scan

## Detection methods

### 1. Class name match
Exact or near-exact match of proposed class name in test directory.

### 2. Method name match
Same method name in a related class.

### 3. Semantic similarity
Similar test scenario description even with different naming.
Patterns to check:
- Same API endpoint being tested
- Same assertion being made
- Same test data scenario

## Output
```
### Duplicate Check Results

| Proposed Test | Existing Match | Confidence | Action |
|---------------|---------------|------------|--------|
| MerchantStatusTests#testActiveStatus | MerchantStatusApiTest#testGetActiveStatus | HIGH | Skip — already covered |
| MerchantStatusTests#testInactiveWithReason | None | - | Create new test |
```

## Notes
- HIGH confidence → do not generate, add to "existing coverage" section
- MEDIUM confidence → check manually before generating
- LOW / None → generate the new test case
- Scan paths: pgp_automation/src/test/java/**/*Test*.java
