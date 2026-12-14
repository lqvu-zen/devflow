---
type: tool_order
before: { tool: Bash, input_match: 'verify\.py|unittest' }
after: { tool: Agent, input_match: 'devflow:reviewer' }
---
