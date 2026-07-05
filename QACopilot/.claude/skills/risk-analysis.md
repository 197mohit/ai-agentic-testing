# Skill: risk-analysis

Assess risk level of code changes for payment gateway regression.

## Inputs
- Changed files list
- Diff summary
- Jira ticket context
- Service memory

## Risk Dimensions

### Business Risk
- Payment flow impact (checkout, UPI, EMI, Card, Wallet)
- Merchant-facing vs internal
- Customer-facing vs backend
- Data loss potential

### Technical Risk
- Core framework changes (highest risk)
- Database schema changes (high risk)
- API contract changes (high risk)
- Configuration changes (medium risk)
- Test-only changes (low risk)

## Risk Levels
- **P0 / CRITICAL** — payment flow broken, data corruption possible
- **P1 / HIGH** — significant feature regression likely
- **P2 / MEDIUM** — edge case regression possible
- **P3 / LOW** — UI/logging/internal tooling

## Output format
```markdown
## Risk Assessment

| Area | Risk Level | Reason |
|------|-----------|--------|
| Payment flow | HIGH | Changed checkout API response schema |
| DB | MEDIUM | New nullable column — migration needed |
| UI | LOW | CSS-only change |

### Overall Risk: HIGH
### Regression Suite Recommended: Full regression
```

## Notes
- autumn/ changes → CRITICAL (all tests at risk)
- payment-automation-util/ changes → HIGH
- pgp_automation/ test changes → LOW for production, HIGH for test validity
