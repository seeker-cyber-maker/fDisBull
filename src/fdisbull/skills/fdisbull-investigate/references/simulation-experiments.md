# Labs: find, predict and test hidden game rules

For management, city, economy and other games whose results come from rules the
screen does not state. Do one lab at a time. Numbers in the examples are invented.

**How much to read.** Experienced: the goal and "Done when". Some practice: also
the **Do** column. New to this, or stuck: every column, one row at a time.

**Keep a notes file** beside the project. After each lab write the goal, facts
found and how, what failed, and the next step. Read it first after any restart.

**Stop rule.** If the same step fails three times, stop repeating it. Write what
you did, saw and expected, then ask for help or do another lab. Never loosen a
check to make it pass.

| You want to | Lab |
| --- | --- |
| Know that the system you study is switched on | [1](#lab-1-check-the-mode) |
| Find the code behind a message or a payment | [2](#lab-2-find-the-rule) |
| Stop reading screenshots | [3](#lab-3-read-the-world-as-data) |
| Show that you understand a rule | [4](#lab-4-predict-then-compare) |
| Know whether one thing causes another | [5](#lab-5-test-a-cause) |
| See a year end or other rare event soon | [6](#lab-6-move-the-clock) |

## Lab 1: check the mode

**Goal:** know the game mode, and that it uses the system you will study.

| Do | You should see | If not |
| --- | --- | --- |
| Write down mode, difficulty and options from the menu | One name for each | Start a new disposable game so you can choose them |
| Find the stored mode: start two modes and compare memory | A value that differs and stays fixed during play | Search near the code that draws the mode menu |
| List the branches that test that value | A few places that skip work | Keep "effect of the mode" as unknown in your notes |

**Why:** a mode can switch a system off and still draw its screen.

**Done when:** you can say which mode you are in and whether the system runs in it.

**Rule to keep:** no effect in the wrong mode proves nothing.

## Lab 2: find the rule

**Goal:** reach the branch that decides a result.

Start from **text** if the game announces the result, or from the **ledger** if it
changes money, score or mood. For the code itself, use [code cues](code-cues.md).

| Do | You should see | If not |
| --- | --- | --- |
| Text: run `fdisbull strings PROJECT` and pick the message | The message and its address or index | It may be in a data file: search the game folder |
| Run `fdisbull xrefs PROJECT ADDRESS` | Code that loads the message | It may be loaded by index: find the table base, then check one message you already know |
| Ledger: find the routine that changes the total and list its callers | One caller for each kind of income or cost | Stop on a write to the total in a live session, then look at who called |
| Read upward from there to the nearest compare and jump | A condition such as "age over 12" | Go up one caller and repeat |

**Done when:** you can write "IF condition THEN result", with the address of the jump.

**Rule to keep:** a message is a clue. The branch is the rule. Some messages are
wrong and some are never used.

## Lab 3: read the world as data

**Goal:** get the map, objects and totals as text, without screenshots.

| Do | You should see | If not |
| --- | --- | --- |
| Pick one object and one number its panel shows | For example, visitor 7 has 45 coins | Choose something that has a panel |
| Find that number in memory, then change it in the game and look again | Both change together | Wrong address: keep the other candidates and repeat |
| Read the same offset for two more objects | Values that match their panels | The record size is wrong: see "Fields, arrays and tables" in the code cues |
| Add a read-only action that returns it, and repeat for the next field | A table you can read in one call | Return the raw bytes too and compare |

**Check four things for each value:**

- **Grid size.** One map tile can belong to cells of several sizes.
- **Age.** Layers update at different times. If a formula fails, read its inputs
  at the moment the game calculates it.
- **Seen or remembered.** Mark an object that left view as last seen, not current.
- **Same object?** Games reuse slots. If the type or owner changes, treat it as new.

**Done when:** each field matched the game's own panel once.

**Rule to keep:** a score or colour you invented is yours. Label it apart from the
game's own values.

## Lab 4: predict, then compare

**Goal:** show that your rule gives the game's own answer.

| Do | You should see | If not |
| --- | --- | --- |
| Write the rule as arithmetic, with rounding, limits and luck range | A formula using only values you can read | Return to Lab 2 for the missing term |
| Save the predicted number or range in your notes | The prediction, dated before the run | Do not run yet |
| Run the event once | A result inside your range | Keep the range. Stop where the change is applied and read each term |
| Try a case that takes another branch or hits a limit | Another match | Your rule covers the first case only: say so |

**Example:** you predict rent of 400 to 440 and the game charges 455. The stop shows
tax at 6 percent, and you had read 5. The rule was right and one input was old.

**Done when:** two different cases match predictions written beforehand.

**Rule to keep:** when a result does not fit, find the term that differs. Do not
widen the range.

## Lab 5: test a cause

**Goal:** know whether A causes B, or whether you were lucky.

| Do | You should see | If not |
| --- | --- | --- |
| Save one starting state. Run it twice, changing nothing | How far two equal runs drift apart | No drift: check that chance is really involved |
| Choose at least five starting random states and use the same ones for every version | A list in your notes | Fewer runs: call the result a first look |
| Write down which version should win, and why | A prediction before the run | Do not run yet |
| Run three versions on each state: without A, with A, and with a dummy A | Three results per state | Report every run, including bad ones |
| Compare B itself, not only the final score | The real A beats the dummy in nearly every state | A is not supported as the cause |

A **dummy A** costs the same, stands in the same place and has the effect removed.
It needs a guarded edit, so label it as research, not normal play.

**Example:** a clinic seems to add 900 residents. Over ten states it wins five and
loses five, and a dummy clinic does as well. The clinic did not cause the growth.
Sickness fell in all ten with the real clinic only, so that effect is supported.

**Done when:** you can give wins and losses for each version over the same states.
If the drift is as large as the effect, add states before deciding.

**Rule to keep:** one before-and-after pair shows a difference, not a cause.

## Lab 6: move the clock

**Goal:** see a rare event soon, on a copy you can throw away.

| Do | You should see | If not |
| --- | --- | --- |
| Restore a disposable state, never the player's save | The normal starting scene | Stop and find the right state |
| Set the clock to shortly **before** the event with a guarded edit | The game shows the new date | Another copy of the date may exist: find what the screen reads |
| Let the game run across the boundary | The event happens | You may have set it on or past the boundary: restore and go earlier |
| Label the result "edited clock" | The label in your notes | Add it now |

**Why it is limited:** visitors, wages and wear had no time to build up, and timers
see a jump. Use it to test the rule at the boundary. To judge a normal year, play one.

**Done when:** the event happened after an ordinary crossing of the boundary.

## Report

For each rule give the condition, how you know it (**read in code**, **seen
happening** or **seen after an edit**) and the number of runs. Keep wrong
predictions and what fixed them. For restore problems, see
[comparing preparations](methodology.md#compare-equivalent-preparations).
