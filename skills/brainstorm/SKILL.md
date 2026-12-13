---
name: brainstorm
description: 'Use when the maintainer has a new idea that is not yet a plan step and wants it talked through before anything is planned or built: what it is for, the ways it could be built, and what it would touch. Use for "let''s brainstorm X", "I have an idea, argue it out", "what are my options for X before we plan it?", "is this idea worth doing, and how?". Do NOT use it to add an idea already decided to the plan, or for status and planning (manage-project), to build a feature already described (add-feature), or to fix a bug (fix-bug).'
---

# Brainstorm an idea

The maintainer brings an idea that is not yet a plan step. Three fresh agents, the voices, argue it from their own angles, and you hand back a brief: 2 or 3 approaches with their trade-offs, where the voices disagreed, the non-goals, what nobody checked, and only the questions whose answer changes what gets built. The maintainer picks; `/devflow:manage-project` turns the pick into plan steps.

## What you never do

- Edit, create or delete a file, the status file and plans included.
- Commit or push.
- Claim or run a plan step.
- Call another skill.
- Run any command but the board command and `brief.py` below and read-only reads (`git log`, `git show`, `git grep`, reading files).

## 1. Take the idea

Keep the idea in the maintainer's words; never restate it as a design.

Read **Project**, **Architecture rules** and **Standing rules** in `.claude/devflow.md`. If the file is missing, stop and tell the user to run `/devflow:setup` first.

Read the Decision log in the status file (`status_file` in `.claude/devflow.json`, else `docs/STATUS.md`). With no status file or no Decision log, say so and go on. Read the Surfaces table in `docs/BEHAVIOUR.md`, if there is one.

The why:

- Given: use it as given.
- Not given, but the request and the project make it plain: write your reading as "I think it's for ...", for the maintainer to correct, and go on.
- Neither: ask for the one or two facts the idea turns on, by name, saying what each answer changes, and stop until the maintainer answers. Never ask what the code or the profile already answers.

## 2. The voices

**The model board.** `python <plugin>/tools/model_check.py --board` (`tools/` is two folders up from this skill's base directory) prints each role's model and effort, where each comes from, and what to pass; on every agent call pass exactly what its `pass` column shows for that role (nothing where it shows nothing), and report each line it marks `floor` or `ignored`.

The voices run on the `brainstorm.voices` row. Send the three calls in one message, so none sees another's answer:

```
Agent({ description: "Brainstorm <idea>: <angle>", subagent_type: "general-purpose", <the voices row's pass>, prompt: <brief> })
```

The angles, one per voice:

- **For**: the strongest honest case for the idea, and the smallest version that delivers its why.
- **Against**: the strongest case against it, or for something smaller: what it costs, what it overlaps with that already exists, a Decision log entry or Standing rule it reopens, and "leave it out" as a real approach.
- **What it touches**: reads the code, `docs/BEHAVIOUR.md` and the profile's **Architecture rules**; names each file, surface and map row the idea reaches and what could break, with a `file:line` or row ID; takes no side.
  Where `docs/BEHAVIOUR.md` has an **Areas** table, it is the map's index and each area's rows are in the file it names under `docs/behaviour/`; read the index, then only the area files you need.

Each brief carries, verbatim:

1. the idea, in the maintainer's words;
2. the reading of its why, marked as the maintainer's or as yours;
3. the three sections read in step 1, whole, as `python <plugin>/tools/brief.py --section Project --section "Architecture rules" --section "Standing rules"` prints them (`tools/` is two folders up from this skill's base directory);
4. the whole Decision log;
5. that voice's angle line, from the list above;
6. "Edit nothing; run nothing but read-only commands.";
7. the return shape below.

The return shape:

- **Reading**: one line, what the voice takes the idea to be for.
- **Approaches**: one or two. Each: what gets built, named as the maintainer would see it, with the files in brackets after; its trade-offs; its size.
- **Claims**: one line each, with its evidence: a `file:line`, a map row, a Decision log date, or the word `unchecked`.
- **Non-goals**: what the idea should not try to do.
- **Questions that change what gets built**: each with what it changes.
- **Not checked**: what the voice did not read or verify.

Each finding is given as what it means for the idea, the file in brackets after. A limit of the idea is a one-line note: the maintainer's scope stands.

## 3. The brief

One final message, in this order. Its only question is which approach to take.

1. **The idea, as I read it**: one or two lines; "I think it's for ..." when the reading of the why is yours.
2. **Approaches**: 2 or 3, from the voices' answers. An idea with one sensible way still gets 2, the other being "leave it out" or the narrowest version. An approach two voices proposed is merged into one, naming both; one you drop gets one line saying why. Each: what gets built, its trade-offs, and which voices backed it. Then `Recommended: <one>, because <why>`, marked as your own view.
3. **Where the voices disagreed**: one item per point, each side's claim on its own line with the voice and its evidence. Never average them into one view, and never settle one yourself.
4. **Non-goals**.
5. **Not checked**: everything on the voices' Not checked lists, minus what another voice did check (name which); plus each surface in `docs/BEHAVIOUR.md` the idea could reach that no voice mentioned; plus each claim marked `unchecked`.
6. **Open questions**: only those whose answer changes what gets built, each naming the approach it changes. None: say "none".
7. **Next**: the paste-ready prompt from step 4.

## 4. Hand over

The maintainer picks. `/devflow:manage-project` turns the pick into plan steps (`manage-project`'s "Adding a plan step", and the planner for a large one); this skill plans nothing itself. End the brief with:

```
/devflow:manage-project I picked <approach> from this brainstorm: <the brief>. Add it to the plan.
```

and say that nothing was written: no file edited, nothing committed, no plan step claimed or run.
