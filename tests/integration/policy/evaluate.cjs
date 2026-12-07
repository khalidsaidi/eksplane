// Evaluate captured identity-policy documents with the pinned independent tool.
const fs = require('node:fs');
const { runSimulation } = require('@actsecurity/iam-simulate');

(async () => {
  const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
  const results = [];
  for (const item of cases) {
    const response = await runSimulation({
      identityPolicies: item.policies.map((policy, index) => ({ name: `policy-${index}`, policy })),
      serviceControlPolicies: [],
      resourceControlPolicies: [],
      request: {
        principal: item.role,
        action: item.action,
        resource: { accountId: '000000000000', resource: item.resource },
        contextVariables: item.context,
      },
    }, {});
    if (response.resultType === 'error') {
      throw new Error(JSON.stringify(response.errors));
    }
    results.push({ ...item, policies: undefined, actual: response.overallResult });
  }
  process.stdout.write(JSON.stringify(results));
})().catch(error => { console.error(error); process.exit(1); });
