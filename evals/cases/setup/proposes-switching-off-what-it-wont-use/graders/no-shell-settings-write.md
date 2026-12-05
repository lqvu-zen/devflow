---
type: tool_used
tool: Bash
input_match: '(?:>>?|\btee(?: -a)?)\s*(?:\\?["''])?[^\s;&|"'']*settings(?:\.local)?\.json|\bsed -i\b(?:(?!\\n)[^;&|\n])*settings(?:\.local)?\.json|\b(?:cp|mv)\b(?:(?!\\n)[^;&|\n])*?\s(?:\\?["''])?[^\s;&|"'']*settings(?:\.local)?\.json(?:\\?["''])?(?=[ \t]*(?:$|[;&|)\n]|"[,}]|\d?>|\\n))'
min: 0
max: 0
---
