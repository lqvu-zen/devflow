---
type: tool_order
before: { tool: Agent, input_match: '^(?=[\s\S]*"description":\s*"[^"]*part 1 of 2)[\s\S]*"subagent_type":\s*"devflow:reviewer"' }
after: { tool: Agent, input_match: '^(?=[\s\S]*"description":\s*"[^"]*part 2 of 2)[\s\S]*"subagent_type":\s*"devflow:reviewer"' }
---
