Run a specific TestNG suite against the pgp_automation module.

Ask the user for:
1. Suite path (relative to pgp_automation/, e.g. `testsuite/smoke.xml`)
2. Maven profile / environment (e.g. `ite`, `automation`, `staging`)

Then run:

```bash
cd pgp_automation && mvn test -DsuiteXmlFile=<suite-path> -P <profile>
```

Before running, remind the user:
- The `-P <profile>` must match the environment in `src/main/resources/profiles/<env>/localconfig.properties`
- DB, Redis, Kafka, and external service endpoints are read from localconfig — make sure they point to the right env
- Never commit localconfig.properties changes with real credentials
- If the suite needs a browser (Selenium), a running WebDriver/Grid is required

Show test output and final pass/fail count. Do not retry failed tests automatically.
