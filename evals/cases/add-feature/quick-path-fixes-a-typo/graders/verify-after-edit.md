---
type: tool_order
before: { tool: Edit, input_match: '"file_path"\s*:\s*"[^"]*BEHAVIOUR\.md"' }
after: { tool: Bash, input_match: 'verify\.py' }
---
