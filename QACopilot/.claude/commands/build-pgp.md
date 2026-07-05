Build the pgp_automation module only (skipping tests), assuming autumn and payment-automation-util are already installed in ~/.m2.

Run this exact command from the workspace root:

```bash
cd pgp_automation && mvn clean install -DskipTests
```

If the team uses a shared settings.xml (e.g. for internal Nexus), the command may need `-s ../settings.xml` — check with the team if you get repository resolution errors.

Show the build output. Report any compilation errors without attempting auto-fixes.
