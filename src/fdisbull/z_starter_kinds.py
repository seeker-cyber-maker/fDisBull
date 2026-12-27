"""What each kind of game adds to the shared starter harness.

An add-on is one Kind. Everything in it is optional except its name and tip.
Write your own in actions.py and pass it to starter(); no core change is needed.
"""

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Kind:
    name: str
    tip: str
    needs: dict = field(default_factory=dict)      # field name -> what it is for
    actions: dict = field(default_factory=dict)    # the same shape as ACTIONS
    check: Callable | None = None                  # check(ctx, book) -> next step or None


def _say(ctx, line, expect=None, guest_ms=None):
    before = ctx.invoke('read-text')['lines']
    reply = ctx.invoke('type', text=line, enter=True, expect=expect, guest_ms=guest_ms)
    after = ctx.invoke('read-text')['lines']
    old = set(before)
    return {'said': line, 'new_lines': [row for row in after if row.strip() and row not in old],
            'screens_now': reply['screens_now'],
            'claim': 'Lines not on the previous screen. A repeated reply can look unchanged.'}


KINDS = {kind.name: kind for kind in (
    Kind('general', 'Name each control as soon as you know what it does.'),
    Kind('text', 'Read the words with read-text. Wait for the prompt before typing.',
         actions={'say': {'handler': _say, 'description': 'Type one line, press Enter, return the new text',
                          'entry': 'text screen at a prompt', 'next_state': 'reply shown'}}),
    Kind('adventure', 'Where you stand and which way you face decide what works.',
         {'x': 'where the hero stands, across', 'y': 'where the hero stands, down',
          'room': 'which room is loaded'}),
    Kind('action', 'The game is faster than you. Use advance with hold, and predict the result first.',
         {'x': 'player position, across', 'y': 'player position, down'}),
    Kind('rts', 'Games reuse unit slots. If a type or owner changes, it is a different unit.',
         {'unit_type': 'type stored in one unit slot', 'unit_owner': 'owner stored in the same slot'}),
    Kind('turn-based', 'The save file holds most of the game. Compare two saves with record-frontier.',
         {'turn': 'turn number or date'}),
    Kind('management', 'Follow the money. Each kind of income or cost has its own rule.',
         {'money': 'cash shown on screen', 'date': 'day, month or year counter'}),
)}
