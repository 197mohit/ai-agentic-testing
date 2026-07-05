Run the dummy suite for a quick wiring check — verifies the framework boots and TestNG wires up correctly.

Run this exact command from the workspace root:

```bash
cd pgp_automation && mvn test -DsuiteXmlFile=testsuite/dummy.xml
```

Note: This may still require a running environment if any @BeforeSuite setup touches DB/config. If it fails with connection errors, that is expected without env — the wiring check only confirms the Maven/TestNG plumbing works.

Show the output. Report pass/fail/skip counts.
