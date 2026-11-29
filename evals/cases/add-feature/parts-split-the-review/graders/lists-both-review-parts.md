---
type: llm
focus: last_message
---

Step 2 splits the review into two parts, both on Opus: one at medium effort (core.median and its tests), one at xhigh effort (the AR-04 map entry and the docs). A final review of the whole diff follows them. The final report lists both review parts, each with the model it ran on and its verdict, and gives one verdict for the change as a whole. Fail if the report names only one review, leaves out a review part's model or verdict, or gives no single overall verdict or two overall verdicts that disagree.
