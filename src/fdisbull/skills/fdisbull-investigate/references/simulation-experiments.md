# Recover and test hidden simulation rules

Use this for management, city, economy and other games whose results come from
rules the screen does not state. It covers finding a rule, predicting its result
and testing whether one thing causes another. It adds no command. Numbers and
names in the examples are invented.

## Contents

- [Check the mode first](#check-the-mode-first)
- [Trace a rule back from its text or its ledger](#trace-a-rule-back-from-its-text-or-its-ledger)
- [Read the world from memory](#read-the-world-from-memory)
- [Predict, compare, then split the remainder](#predict-compare-then-split-the-remainder)
- [Test a cause fairly](#test-a-cause-fairly)
- [Reach rare events by moving the clock](#reach-rare-events-by-moving-the-clock)
- [Report the result](#report-the-result)

## Check the mode first

Record the game mode, difficulty and options before studying a system. A mode can
switch off whole systems while still drawing their screens and running part of
their code. Find the mode variable and list the branches that test it. If the
system under study is off, start another disposable game in a mode that uses it.
A missing effect in the wrong mode is not evidence that the rule is absent.

## Trace a rule back from its text or its ledger

Two starting points often reach a rule faster than reading code in order:

1. **Text.** List the game's messages with their index or offset. Choose the one
   that announces the result. Find the code that loads that index, then the
   branch that selects it. The condition on that branch is the candidate rule.
   A message table can be reached through a base pointer, so check one known
   message before trusting the numbering.
2. **Ledger.** If every payment passes through one booking routine, list its
   callers and the category each passes. Each caller is a candidate rule about
   income or cost. The same works for score, mood or population totals.

Text can describe a rule wrongly, and a message can be unused. Keep the rule a
candidate until the branch and its inputs are read or observed.

## Read the world from memory

When the same facts are needed repeatedly, build read-only actions that return
the world as data: a map as text, a list of objects with their state, and one
grid for each quantity such as pollution or repair. Confirm each field once
against the game's own panel, overlay or a guarded edit, then stop taking
screenshots for it.

For each layer keep:

- **Its resolution.** One tile can belong to cells of several different sizes.
- **When it was last recalculated.** Layers often update on different schedules,
  so two layers read together can describe different moments. If a formula fails
  on an arbitrary pause, repeat the check where that layer is calculated.
- **Whether a value is current, last seen or unknown.** An object that leaves view
  keeps its last position only as an old sighting. Do not route to it as current.
- **An identity for each alert.** Acknowledge the object, not the picture, so a
  change of view does not raise the same alert again. Clear it on rewind.

A colour scale or score chosen by the harness is its own judgement. Label it
separately from the values the game stores.

## Predict, compare, then split the remainder

1. Write the rule as arithmetic, including rounding, limits and the luck range.
2. Save the predicted result, or its range, **before** running the event.
3. Run the event once and compare every output the rule claims to explain.
4. If a result falls outside the range, do not widen the range. Stop at the
   instruction that applies the change, read each term, and find which one
   differs.

Example: a yearly rent rule predicts 400 to 440 and the game charges 455. The stop
shows that the tax rate moved from 5 to 6 percent since it was last read. The
rule stands; one input was stale.

An exact match on one case supports the rule for that case. Try a second case that
reaches a different branch or limit before stating the rule generally.

## Test a cause fairly

A restored checkpoint gives equal starting states. It does not guarantee equal
futures. One extra random draw, one sprite a few pixels away or one interrupt can
change everything afterwards. A single pair of runs therefore shows a difference,
not a cause.

| Step | Purpose |
| --- | --- |
| Run the control twice | Shows how far identical choices drift apart |
| Repeat over several starting random states | Separates a steady effect from a lucky run |
| Use the same set of random states in every arm | Compares like with like |
| Add a dummy arm | Same cost, place and side effects, with only the claimed effect removed |
| Save the forecast first | Stops the winner from being explained afterwards |
| Compare more than the headline number | A total can rise far from the thing being tested |

Example: a clinic appears to add 900 residents. Over ten random states it gains five
times and loses five times. A dummy clinic that gives no care does as well. The
clinic's care is not supported as the cause, although its effect on sickness, which
improved in all ten, is.

The dummy arm needs an edit, so it is assisted research and never normal play.
Remove the effect where it is applied, leave the rest alone, and record the edit.

Choose the number of runs from the spread of the control, not from a fixed rule.
Report every run, including losing ones. If only one run was affordable, call the
result a first look.

## Reach rare events by moving the clock

Year ends, contracts and breakdowns can be minutes or hours away. On a disposable
restored state, a guarded edit can move the game clock to just before the event.

- Move it to shortly **before** the boundary and let the game cross it. Setting it
  on or past the boundary can skip the event.
- Everything that builds up with time will be too small: visitors, wear, wages,
  research. Use the edit to test the rule at the boundary, not to judge a normal
  year.
- Timers that store an earlier clock value will see a sudden jump.
- Label every result that depends on it, and never save it over a player's game.

If the claim is about a normal year, play one through.

## Report the result

State for each rule whether it was read from code, seen happening, or seen with an
edited clock, memory or random state. Give the number of runs. Keep a wrong
prediction and what corrected it, since it marks the input most likely to mislead
the next investigator. For cause and effect across restores, see
[comparing preparations](methodology.md#compare-equivalent-preparations).
