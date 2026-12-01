# UI bugs

A bug is a UI bug when it shows on a UI surface that **Design system** lists under UI surfaces. Without a **Design system** section, or when the bug is not on a UI surface, none of this applies and the phases run exactly as written. When it applies, each brief below also carries:

- **Designer (step 3):** the whole **Design system** section and the whole design-system file, verbatim, and the path of the core checklist (`references/ui/core.md`, two folders up from this skill's base directory; pass it as an absolute path), and: *"UI bug. Add the UI item from your instructions: the states, sizes and inputs the bug shows in and the ones the fix must not break."*
- **Implementer (step 4):** the plan's UI item, the **Design system** section and the design-system file, verbatim, and: *"Use the design system's tokens; no hard-coded colour, size, spacing, radius or duration that a token covers. Follow See it working to take a screenshot of the broken state before the fix and of each state the plan names after it, and report any you could not reach, with the reason. Keep screenshots in your scratchpad, never in the repo."*
- **Reviewer (step 5):** the plan's UI item, the **Design system** section, the design-system file, and the path of the core checklist (`references/ui/core.md`, two folders up from this skill's base directory; pass it as an absolute path), and: *"UI bug. Check the diff against the design system and the core checklist as your instructions say."* Also pass the absolute path of `motion.md` (same folder as `core.md`) and add: *"When the diff moves something, apply motion.md §5 as your instructions say."*

The states the implementer could not reach go in the report to the user as "needs a human".
