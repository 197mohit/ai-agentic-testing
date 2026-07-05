Build all modules: autumn + payment-automation-util + pgp_automation using the ALL profile.

Run this exact command from the workspace root:

```bash
cd autumn && mvn clean install -P ALL
```

Dependency chain built in order: autumn → payment-automation-util → pgp_automation.

Show the full build output. If any module fails, identify which one and show the error. Do not attempt fixes automatically — report and stop.

Note: This installs all three modules to ~/.m2. VPN may be required if Nexus dependencies are needed.
